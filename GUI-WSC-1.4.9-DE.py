#!/usr/bin/env python3

import json
import os
import queue
import shlex
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk, filedialog, messagebox, simpledialog, scrolledtext

CONFIG_FILE = os.path.expanduser("~/.wsc_gui_config.json")

DEFAULT_CONFIG = {
    "base_dir": os.getcwd(),
    "install_prefix": "/usr/local",
    "build_type": "WOW64",          # WOW64 | 32BIT | 64BIT
    "threads": str(os.cpu_count() or 1),
    "stg_args": "--all",
    "args_32": "",
    "args_64": "--enable-win64",
    "wine_version": "LUG-wine-HEAD",
    "contool": "docker",            # docker | podman
    "dockerfile_ver": "18",         # 18 | 19
}

def load_config():
    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            pass
    return cfg


def save_config(cfg):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
    except Exception:
        pass


DOCKERFILE_64 = {
    "18": """FROM ubuntu:18.04 AS BUILD64
ENV build_cores {threads}
ARG http_proxy
ENV http_proxy=${{http_proxy}}
ENV https_proxy=${{http_proxy}}

RUN sed -Ei 's/^# deb-src /deb-src /' /etc/apt/sources.list \\
    && apt-get update \\
    && apt-get install git ccache libvulkan-dev -y \\
    && dpkg --add-architecture i386 \\
    && apt-get build-dep wine -y \\
    && apt-get build-dep wine-development -y \\
    && /usr/sbin/update-ccache-symlinks

COPY scripts/build64.sh build64.sh
RUN chmod +x build64.sh
RUN mkdir /build
VOLUME [ "/build" ]
""",
    "19": """FROM ubuntu:19.10 AS BUILD64
ENV build_cores {threads}
ARG http_proxy
ENV http_proxy=${{http_proxy}}
ENV https_proxy=${{http_proxy}}

RUN sed -Ei 's/^# deb-src /deb-src /' /etc/apt/sources.list \\
    && apt-get update \\
    && apt-get install git ccache -y \\
    && dpkg --add-architecture i386 \\
    && apt-get build-dep wine -y \\
    && apt-get build-dep wine-development -y \\
    && /usr/sbin/update-ccache-symlinks

COPY ./scripts/build64.sh build64.sh
RUN chmod +x build64.sh
RUN mkdir /build
VOLUME [ "/build" ]
""",
}

DOCKERFILE_32 = {
    "18": """FROM i386/ubuntu:18.04 AS BUILD32
ENV build_cores {threads}
ARG http_proxy
ENV http_proxy=${{http_proxy}}
ENV https_proxy=${{http_proxy}}

RUN sed -Ei 's/^# deb-src /deb-src /' /etc/apt/sources.list \\
    && apt-get update \\
    && apt-get install git ccache libvulkan-dev:i386 -y \\
    && apt-get build-dep wine -y \\
    && apt-get build-dep wine-development -y \\
    && /usr/sbin/update-ccache-symlinks

COPY scripts/build32.sh build32.sh
RUN chmod +x build32.sh
RUN mkdir /build
VOLUME [ "/build" ]
""",
    "19": """FROM i386/ubuntu:19.10 AS BUILD32
ENV build_cores {threads}
ARG http_proxy
ENV http_proxy=${{http_proxy}}
ENV https_proxy=${{http_proxy}}

RUN sed -Ei 's/^# deb-src /deb-src /' /etc/apt/sources.list \\
    && apt-get update \\
    && apt-get install git ccache -y \\
    && apt-get build-dep wine -y \\
    && apt-get build-dep wine-development -y \\
    && /usr/sbin/update-ccache-symlinks

COPY scripts/build32.sh build32.sh
RUN chmod +x build32.sh
RUN mkdir /build
VOLUME [ "/build" ]
""",
}

BUILD64_SH = """#!/bin/bash
set -e
export PATH="./ccache:$PATH"

ccache -F 0 && ccache -M 0
ccache --set-config=cache_dir=/build/data64/ccache

cd /build/data64/wine-cfg
/build/wine-source/configure --enable-win64 --prefix=/build/data64/build

make -j{threads} install
"""

BUILD32_SH = """#!/bin/bash
set -e
export PATH="./ccache:$PATH"

ccache -F 0 && ccache -M 0
ccache --set-config=cache_dir=/build/data32/ccache

cd /build/data32/wine-tools
/build/wine-source/configure --prefix=/build/data32/build/

make -j{threads} install

cd /build/data32/wine-cfg
/build/wine-source/configure --with-wine64=/build/data64/build/ --with-wine-tools=/build/data32/wine-tools --prefix=/build/data32/build/

make -j{threads} install
"""

class WSCGui(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("Wine Source Control - GUI")
        self.geometry("980x720")
        self.minsize(860, 600)

        self.cfg = load_config()
        self.log_queue = queue.Queue()
        self.current_proc = None
        self.busy = False

        self._build_menu()
        self._build_vars()
        self._build_widgets()
        self._poll_log_queue()

        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---------------------------------------------------------------- UI --

    def _build_menu(self):
        menubar = tk.Menu(self)
        filemenu = tk.Menu(menubar, tearoff=0)
        filemenu.add_command(label="Arbeitsverzeichnis wählen …", command=self.choose_base_dir)
        filemenu.add_separator()
        filemenu.add_command(label="Beenden", command=self._on_close)
        menubar.add_cascade(label="Datei", menu=filemenu)

        helpmenu = tk.Menu(menubar, tearoff=0)
        helpmenu.add_command(label="Über", command=self._show_about)
        helpmenu.add_command(label="Copyright", command=self._show_copyright)
        menubar.add_cascade(label="Hilfe", menu=helpmenu)
        self.config(menu=menubar)

    def _build_vars(self):
        self.var_base_dir = tk.StringVar(value=self.cfg["base_dir"])
        self.var_prefix = tk.StringVar(value=self.cfg["install_prefix"])
        self.var_build_type = tk.StringVar(value=self.cfg["build_type"])
        self.var_threads = tk.StringVar(value=self.cfg["threads"])
        self.var_stg_args = tk.StringVar(value=self.cfg["stg_args"])
        self.var_args32 = tk.StringVar(value=self.cfg["args_32"])
        self.var_args64 = tk.StringVar(value=self.cfg["args_64"])
        self.var_runner_name = tk.StringVar(value=self.cfg["wine_version"])
        self.var_contool = tk.StringVar(value=self.cfg["contool"])
        self.var_dockerver = tk.StringVar(value=self.cfg["dockerfile_ver"])

    def _build_widgets(self):
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Arbeitsverzeichnis:").pack(side="left")
        ttk.Entry(top, textvariable=self.var_base_dir, width=60).pack(side="left", padx=6, fill="x", expand=True)
        ttk.Button(top, text="Durchsuchen …", command=self.choose_base_dir).pack(side="left")

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.tab_sources = ttk.Frame(nb, padding=10)
        self.tab_build = ttk.Frame(nb, padding=10)
        self.tab_settings = ttk.Frame(nb, padding=10)
        self.tab_runner = ttk.Frame(nb, padding=10)

        nb.add(self.tab_sources, text="Quellen / Git")
        nb.add(self.tab_build, text="Build && Install")
        nb.add(self.tab_settings, text="Build-Optionen")
        nb.add(self.tab_runner, text="Lutris-Runner")

        self._build_sources_tab()
        self._build_build_tab()
        self._build_settings_tab()
        self._build_runner_tab()

        # Log-Konsole
        logframe = ttk.LabelFrame(self, text="Ausgabe", padding=6)
        logframe.pack(fill="both", expand=True, padx=8, pady=(0, 8))

        self.log_widget = scrolledtext.ScrolledText(
            logframe, height=14, bg="#101010", fg="#d0d0d0",
            insertbackground="#d0d0d0", font=("monospace", 10)
        )
        self.log_widget.pack(fill="both", expand=True, side="left")

        logbtns = ttk.Frame(logframe)
        logbtns.pack(side="right", fill="y", padx=(6, 0))
        ttk.Button(logbtns, text="Log leeren", command=self._clear_log).pack(fill="x", pady=2)
        self.btn_cancel = ttk.Button(logbtns, text="Abbrechen", command=self._cancel_current, state="disabled")
        self.btn_cancel.pack(fill="x", pady=2)

        self.status_var = tk.StringVar(value="Bereit.")
        status = ttk.Label(self, textvariable=self.status_var, relief="sunken", anchor="w")
        status.pack(fill="x", side="bottom")

    # --- Tab: Quellen / Git --------------------------------------------

    def _build_sources_tab(self):
        f = self.tab_sources

        grp1 = ttk.LabelFrame(f, text="Quellen holen / aktualisieren", padding=8)
        grp1.pack(fill="x", pady=4)
        ttk.Button(grp1, text="Wine Vanilla prüfen (git pull)", command=self.check_vanilla).grid(row=0, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(grp1, text="Wine Staging prüfen (git pull)", command=self.check_staging).grid(row=0, column=1, padx=4, pady=4, sticky="ew")
        ttk.Button(grp1, text="Neue Vanilla-Quelle holen (clone)", command=self.get_new_vanilla).grid(row=1, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(grp1, text="Neue Staging-Quelle holen (clone)", command=self.get_new_staging).grid(row=1, column=1, padx=4, pady=4, sticky="ew")
        ttk.Button(grp1, text="Bestimmte Release-Version holen …", command=self.get_release).grid(row=2, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(grp1, text="Installierte Wine-Version prüfen", command=self.check_installed_wine).grid(row=2, column=1, padx=4, pady=4, sticky="ew")
        for c in range(2):
            grp1.columnconfigure(c, weight=1)

        grp2 = ttk.LabelFrame(f, text="Workdir vorbereiten", padding=8)
        grp2.pack(fill="x", pady=4)
        ttk.Button(grp2, text="Vanilla → workdir kopieren", command=self.copy_vanilla_to_workdir).grid(row=0, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(grp2, text="Staging-Patches injizieren", command=self.inject_staging).grid(row=0, column=1, padx=4, pady=4, sticky="ew")
        ttk.Button(grp2, text="Eigene Patches anwenden (./patches/*.patch)", command=self.apply_patches).grid(row=1, column=0, columnspan=2, padx=4, pady=4, sticky="ew")
        for c in range(2):
            grp2.columnconfigure(c, weight=1)

        grp3 = ttk.LabelFrame(f, text="Git-Verwaltung (SHA1 / Commits)", padding=8)
        grp3.pack(fill="x", pady=4)
        ttk.Button(grp3, text="Aktuellen Staging-SHA1 anzeigen", command=self.get_staging_sha1).grid(row=0, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(grp3, text="Workdir auf Staging-SHA1 rebasen", command=self.rebase_to_staging_sha1).grid(row=0, column=1, padx=4, pady=4, sticky="ew")
        ttk.Button(grp3, text="Änderungen stashen & auf Vanilla zurücksetzen", command=self.stash_reset_vanilla).grid(row=1, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(grp3, text="Workdir auf SHA1 zurücksetzen …", command=self.rebase_workdir_custom).grid(row=1, column=1, padx=4, pady=4, sticky="ew")
        ttk.Button(grp3, text="Staging-Quelle auf SHA1 zurücksetzen …", command=self.rebase_staging_custom).grid(row=2, column=0, padx=4, pady=4, sticky="ew")
        ttk.Button(grp3, text="Commit aus workdir reverten …", command=self.revert_commit).grid(row=2, column=1, padx=4, pady=4, sticky="ew")
        for c in range(2):
            grp3.columnconfigure(c, weight=1)

    # --- Tab: Build & Install --------------------------------------------

    def _build_build_tab(self):
        f = self.tab_build

        info = ttk.Label(
            f,
            text="Baut ./workdir gemäß den Optionen aus dem Tab 'Build-Optionen' in ./build/wine-32 bzw. ./build/wine-64.",
            wraplength=800, justify="left"
        )
        info.pack(anchor="w", pady=(0, 10))

        grp = ttk.LabelFrame(f, text="Aktionen", padding=8)
        grp.pack(fill="x", pady=4)
        ttk.Button(grp, text="Wine bauen (configure + make)", command=self.build_wine).grid(row=0, column=0, padx=4, pady=6, sticky="ew")
        ttk.Button(grp, text="Installieren (make install)", command=self.install_wine).grid(row=0, column=1, padx=4, pady=6, sticky="ew")
        ttk.Button(grp, text="Installieren mit sudo …", command=self.sudo_install_wine).grid(row=1, column=0, padx=4, pady=6, sticky="ew")
        ttk.Button(grp, text="Installierte Wine-Version prüfen", command=self.check_installed_wine).grid(row=1, column=1, padx=4, pady=6, sticky="ew")
        for c in range(2):
            grp.columnconfigure(c, weight=1)

    # --- Tab: Build-Optionen ---------------------------------------------

    def _build_settings_tab(self):
        f = self.tab_settings

        grp = ttk.LabelFrame(f, text="Wine-Build-Typ", padding=8)
        grp.pack(fill="x", pady=4)
        for i, (val, label) in enumerate([
            ("WOW64", "BiArch (WOW64) - 32+64 Bit"),
            ("32BIT", "Nur 32-Bit"),
            ("64BIT", "Nur 64-Bit"),
        ]):
            ttk.Radiobutton(grp, text=label, value=val, variable=self.var_build_type).grid(row=0, column=i, padx=8, pady=4, sticky="w")

        grp2 = ttk.LabelFrame(f, text="Konfiguration", padding=8)
        grp2.pack(fill="x", pady=4)

        rows = [
            ("Installations-Prefix:", self.var_prefix, True, self._choose_prefix),
            ("Compile-Threads:", self.var_threads, False, None),
            ("Staging-Patchset-Optionen:", self.var_stg_args, False, None),
            ("configure-Argumente (32-Bit):", self.var_args32, False, None),
            ("configure-Argumente (64-Bit):", self.var_args64, False, None),
        ]
        for r, (label, var, has_btn, cb) in enumerate(rows):
            ttk.Label(grp2, text=label).grid(row=r, column=0, sticky="w", padx=4, pady=4)
            ttk.Entry(grp2, textvariable=var, width=50).grid(row=r, column=1, sticky="ew", padx=4, pady=4)
            if has_btn:
                ttk.Button(grp2, text="…", width=3, command=cb).grid(row=r, column=2, padx=2)
        grp2.columnconfigure(1, weight=1)

        ttk.Button(f, text="Optionen speichern", command=self._persist_settings).pack(anchor="e", pady=8)

    def _choose_prefix(self):
        d = filedialog.askdirectory(title="Installations-Prefix wählen")
        if d:
            self.var_prefix.set(d)

    # --- Tab: Lutris-Runner (Docker/Podman) ------------------------------

    def _build_runner_tab(self):
        f = self.tab_runner

        grp = ttk.LabelFrame(f, text="Container-Einstellungen", padding=8)
        grp.pack(fill="x", pady=4)

        ttk.Label(grp, text="Container-Tool:").grid(row=0, column=0, sticky="w", padx=4, pady=4)
        ttk.Combobox(grp, textvariable=self.var_contool, values=["docker", "podman"], width=12, state="readonly").grid(row=0, column=1, sticky="w", padx=4, pady=4)

        ttk.Label(grp, text="Build-Basis:").grid(row=0, column=2, sticky="w", padx=4, pady=4)
        ttk.Combobox(grp, textvariable=self.var_dockerver, values=["18", "19"], width=6, state="readonly").grid(row=0, column=3, sticky="w", padx=4, pady=4)
        ttk.Label(grp, text="(Ubuntu 18.04 / 19.10)").grid(row=0, column=4, sticky="w", padx=4, pady=4)

        ttk.Label(grp, text="Runner-Name:").grid(row=1, column=0, sticky="w", padx=4, pady=4)
        ttk.Entry(grp, textvariable=self.var_runner_name, width=30).grid(row=1, column=1, columnspan=2, sticky="ew", padx=4, pady=4)

        grp2 = ttk.LabelFrame(f, text="Aktionen", padding=8)
        grp2.pack(fill="x", pady=8)
        ttk.Button(grp2, text="Container-Umgebung einrichten (Images bauen)", command=self.setup_container_env).grid(row=0, column=0, padx=4, pady=6, sticky="ew")
        ttk.Button(grp2, text="Lutris-Runner bauen", command=self.build_runner).grid(row=0, column=1, padx=4, pady=6, sticky="ew")
        ttk.Button(grp2, text="Verfügbare Images anzeigen", command=self.list_images).grid(row=1, column=0, columnspan=2, padx=4, pady=6, sticky="ew")
        for c in range(2):
            grp2.columnconfigure(c, weight=1)

        info = ttk.Label(
            f,
            text=("Baut Wine in einem Ubuntu-Container (32/64-Bit getrennt) und erzeugt einen fertigen\n"
                  "Runner-Ordner unter ./build/<Runner-Name>, den du z.B. in Lutris einbinden kannst."),
            wraplength=800, justify="left"
        )
        info.pack(anchor="w", pady=(6, 0))

    # ------------------------------------------------------------ Helper --

    def _persist_settings(self):
        self.cfg.update({
            "base_dir": self.var_base_dir.get(),
            "install_prefix": self.var_prefix.get(),
            "build_type": self.var_build_type.get(),
            "threads": self.var_threads.get(),
            "stg_args": self.var_stg_args.get(),
            "args_32": self.var_args32.get(),
            "args_64": self.var_args64.get(),
            "wine_version": self.var_runner_name.get(),
            "contool": self.var_contool.get(),
            "dockerfile_ver": self.var_dockerver.get(),
        })
        save_config(self.cfg)
        self._log("[Einstellungen gespeichert]\n")

    def choose_base_dir(self):
        d = filedialog.askdirectory(title="Arbeitsverzeichnis wählen", initialdir=self.var_base_dir.get() or os.getcwd())
        if d:
            self.var_base_dir.set(d)
            self._persist_settings()

    def _show_about(self):
        messagebox.showinfo(
            "Über",
            "Wine Source Control - GUI\n\n"
            "Grafische Oberfläche für das gleichnamige Bash-Skript zum Holen,\n"
            "Patchen und Kompilieren von Wine (Vanilla + Staging), inkl.\n"
            "Lutris-Runner-Build via Docker/Podman.\n\n"
            "Original-Skript: rawfoxDE | Representative of LUG"
        )

    def _show_copyright(self):
        messagebox.showinfo(
            "Copyright",
            "Copyright © 2026 Thilo Clasen. Alle Rechte vorbehalten."
        )

    def _on_close(self):
        self._persist_settings()
        self.destroy()

    def base_dir(self):
        d = self.var_base_dir.get().strip() or os.getcwd()
        os.makedirs(d, exist_ok=True)
        return d

    # ---------------------------------------------------------- Logging --

    def _log(self, text):
        self.log_queue.put(text)

    def _clear_log(self):
        self.log_widget.delete("1.0", tk.END)

    def _poll_log_queue(self):
        try:
            while True:
                text = self.log_queue.get_nowait()
                self.log_widget.insert(tk.END, text)
                self.log_widget.see(tk.END)
        except queue.Empty:
            pass
        self.after(100, self._poll_log_queue)

    def _set_busy(self, busy):
        self.busy = busy
        self.btn_cancel.config(state="normal" if busy else "disabled")
        self.status_var.set("Läuft …" if busy else "Bereit.")

    # ------------------------------------------------------- Ausführung --

    def run_shell(self, cmd, cwd=None, stdin_text=None, on_done=None):
        """Führt einen Shell-Befehl (bash -c) im Hintergrund aus und
        streamt die Ausgabe live in die Log-Konsole."""
        if self.busy:
            messagebox.showwarning("Bitte warten", "Es läuft bereits ein Vorgang. Bitte abwarten oder abbrechen.")
            return
        cwd = cwd or self.base_dir()
        self._log(f"\n$ {cmd}\n(in {cwd})\n")
        self._set_busy(True)

        def worker():
            try:
                proc = subprocess.Popen(
                    ["bash", "-c", cmd],
                    cwd=cwd,
                    stdin=subprocess.PIPE if stdin_text is not None else None,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    bufsize=1,
                )
                self.current_proc = proc
                if stdin_text is not None:
                    try:
                        proc.stdin.write(stdin_text + "\n")
                        proc.stdin.close()
                    except Exception:
                        pass
                for line in proc.stdout:
                    self._log(line)
                proc.wait()
                self._log(f"\n[Beendet mit Exit-Code {proc.returncode}]\n")
            except FileNotFoundError as e:
                self._log(f"\n[FEHLER] Befehl nicht gefunden: {e}\n")
            except Exception as e:
                self._log(f"\n[FEHLER] {e}\n")
            finally:
                self.current_proc = None
                self._set_busy(False)
                if on_done:
                    self.after(0, on_done)

        threading.Thread(target=worker, daemon=True).start()

    def _cancel_current(self):
        if self.current_proc and self.current_proc.poll() is None:
            self.current_proc.terminate()
            self._log("\n[Abgebrochen durch Benutzer]\n")

    def _ask(self, title, prompt):
        return simpledialog.askstring(title, prompt, parent=self)

    # -------------------------------------------------- Quellen / Git --

    def check_vanilla(self):
        self.run_shell("cd wine-vanilla && git pull")

    def check_staging(self):
        self.run_shell("cd wine-staging && git pull")

    def get_new_vanilla(self):
        if not messagebox.askyesno("Bestätigen", "Der bestehende Ordner 'wine-vanilla' wird gelöscht und neu geklont. Fortfahren?"):
            return
        self.run_shell(
            "rm -rf ./wine-vanilla && "
            "git clone git://source.winehq.org/git/wine.git ./wine-vanilla"
        )

    def get_new_staging(self):
        if not messagebox.askyesno("Bestätigen", "Der bestehende Ordner 'wine-staging' wird gelöscht und neu geklont. Fortfahren?"):
            return
        self.run_shell(
            "rm -rf ./wine-staging && "
            "git clone https://github.com/wine-staging/wine-staging.git ./wine-staging"
        )

    def get_release(self):
        ver = self._ask("Release-Version", "Version eingeben (z.B. 8.0):")
        if not ver:
            return
        ver = shlex.quote(ver)
        cmd = (
            "rm -rf ./wine-vanilla ./wine-staging && "
            "mkdir -p ./cache ./wine-vanilla ./wine-staging && "
            "cd ./cache && "
            f"wget -q https://github.com/wine-staging/wine-staging/archive/v{ver}.tar.gz && "
            f"tar -xzf ./v{ver}.tar.gz && "
            f"cp -r ./wine-staging-{ver}/* ../wine-staging && "
            f"wget -q https://github.com/wine-mirror/wine/archive/wine-{ver}.tar.gz && "
            f"tar -xzf ./wine-{ver}.tar.gz && "
            f"cp -r ./wine-wine-{ver}/* ../wine-vanilla"
        )
        self.run_shell(cmd)

    def copy_vanilla_to_workdir(self):
        if not messagebox.askyesno("Bestätigen", "workdir wird gelöscht und aus wine-vanilla neu erstellt. Fortfahren?"):
            return
        self.run_shell("rm -rf ./workdir && cp -rf ./wine-vanilla ./workdir")

    def inject_staging(self):
        stg = self.var_stg_args.get() or "--all"
        self.run_shell(
            "cd ./workdir && "
            "ln -sf ../wine-staging/patches patches && "
            f"./patches/patchinstall.sh {stg}"
        )

    def apply_patches(self):
        self.run_shell(
            'cd ./workdir && '
            'for file in ../patches/*.patch; do '
            'echo "------> Patch $file"; '
            'patch -l -p1 < "$file"; '
            'done; echo "NO MORE PATCHES"'
        )

    def get_staging_sha1(self):
        self.run_shell("./wine-staging/patches/patchinstall.sh --upstream-commit")

    def rebase_to_staging_sha1(self):
        messagebox.showinfo(
            "Hinweis",
            "Ermittle zuerst den Staging-SHA1 über 'Aktuellen Staging-SHA1 anzeigen',\n"
            "und trage ihn dann hier ein."
        )
        sha = self._ask("Staging-SHA1", "SHA1-Hash eingeben, auf den workdir zurückgesetzt werden soll:")
        if not sha:
            return
        self.run_shell(f"cd ./workdir && git reset --hard {shlex.quote(sha)}")

    def stash_reset_vanilla(self):
        self.run_shell("cd ./workdir && git stash && git pull")

    def rebase_workdir_custom(self):
        sha = self._ask("SHA1", "SHA1 eingeben, auf den workdir zurückgesetzt werden soll:")
        if not sha:
            return
        self.run_shell(f"cd ./workdir && git reset --hard {shlex.quote(sha)}")

    def rebase_staging_custom(self):
        sha = self._ask("SHA1", "SHA1 eingeben, auf den wine-staging zurückgesetzt werden soll:")
        if not sha:
            return
        self.run_shell(f"cd ./wine-staging && git reset --hard {shlex.quote(sha)}")

    def revert_commit(self):
        sha = self._ask("Commit reverten", "SHA1 des Commits eingeben, der aus workdir revertet werden soll:")
        if not sha:
            return
        self.run_shell(f"cd ./workdir && git revert --no-edit {shlex.quote(sha)}")

    # -------------------------------------------------------- Build/Install --

    def _cflags(self):
        return "-march=native -O3 -pipe -fstack-protector-strong"

    def build_wine(self):
        prefix = shlex.quote(self.var_prefix.get() or "/usr/local")
        threads = shlex.quote(self.var_threads.get() or "1")
        a32 = self.var_args32.get()
        a64 = self.var_args64.get()
        btype = self.var_build_type.get()
        cflags = self._cflags()

        cmd32 = (
            f'mkdir -p ./build/wine-32 && cd ./build/wine-32 && '
            f'../../workdir/configure --prefix={prefix} CC="ccache gcc" CFLAGS="{cflags}" {a32} '
            f'&& make -j{threads}'
        )
        cmd64 = (
            f'mkdir -p ./build/wine-64 && cd ./build/wine-64 && '
            f'../../workdir/configure --prefix={prefix} CC="ccache gcc" CFLAGS="{cflags}" {a64} '
            f'&& make -j{threads}'
        )
        cmd_wow64 = (
            f'{cmd64} && cd ../.. && '
            f'mkdir -p ./build/wine-32 && cd ./build/wine-32 && '
            f'PKG_CONFIG_PATH=/usr/lib/pkgconfig ../../workdir/configure --prefix={prefix} '
            f'CC="ccache gcc" CFLAGS="{cflags}" --with-wine64=../wine-64 {a32} '
            f'&& make -j{threads}'
        )

        if not messagebox.askyesno("Build starten", f"Wine wird jetzt im Modus '{btype}' gebaut (./build wird zuvor geleert). Fortfahren?"):
            return

        base = self.base_dir()
        self.run_shell(f"rm -rf ./build/wine-32 ./build/wine-64", cwd=base)

        if btype == "32BIT":
            self.run_shell(cmd32, cwd=base)
        elif btype == "64BIT":
            self.run_shell(cmd64, cwd=base)
        else:  # WOW64
            self.run_shell(cmd_wow64, cwd=base)

    def install_wine(self):
        btype = self.var_build_type.get()
        if btype == "32BIT":
            cmd = "cd ./build/wine-32 && make install"
        elif btype == "64BIT":
            cmd = "cd ./build/wine-64 && make install"
        else:
            cmd = "cd ./build/wine-32 && make install && cd ../wine-64 && make install"
        self.run_shell(cmd)

    def sudo_install_wine(self):
        pw = simpledialog.askstring("sudo-Passwort", "sudo-Passwort eingeben:", show="*", parent=self)
        if pw is None:
            return
        btype = self.var_build_type.get()
        if btype == "32BIT":
            cmd = "cd ./build/wine-32 && sudo -S make install"
        elif btype == "64BIT":
            cmd = "cd ./build/wine-64 && sudo -S make install"
        else:
            cmd = "cd ./build/wine-32 && sudo -S make install && cd ../wine-64 && sudo -S make install"
        self.run_shell(cmd, stdin_text=pw)

    def check_installed_wine(self):
        self.run_shell("wine --version")

    # -------------------------------------------------------- Runner/Container --

    def _write_container_files(self):
        base = self.base_dir()
        threads = self.var_threads.get() or "1"
        dver = self.var_dockerver.get()

        scripts_dir = os.path.join(base, "scripts")
        os.makedirs(scripts_dir, exist_ok=True)

        with open(os.path.join(base, "Dockerfile.64bit"), "w") as fh:
            fh.write(DOCKERFILE_64[dver].format(threads=threads))
        with open(os.path.join(base, "Dockerfile.32bit"), "w") as fh:
            fh.write(DOCKERFILE_32[dver].format(threads=threads))
        with open(os.path.join(scripts_dir, "build64.sh"), "w") as fh:
            fh.write(BUILD64_SH.format(threads=threads))
        with open(os.path.join(scripts_dir, "build32.sh"), "w") as fh:
            fh.write(BUILD32_SH.format(threads=threads))
        os.chmod(os.path.join(scripts_dir, "build64.sh"), 0o777)
        os.chmod(os.path.join(scripts_dir, "build32.sh"), 0o777)

    def setup_container_env(self):
        tool = self.var_contool.get()
        if not messagebox.askyesno(
            "Container-Umgebung einrichten",
            f"Dockerfiles/Scripts werden erzeugt und mit '{tool}' gebaut. Das kann dauern. Fortfahren?"
        ):
            return
        try:
            self._write_container_files()
        except Exception as e:
            messagebox.showerror("Fehler", f"Dateien konnten nicht erzeugt werden:\n{e}")
            return
        cmd = (
            f"{tool} build --pull --rm --tag wine-builder64:latest -f Dockerfile.64bit . && "
            f"{tool} build --pull --rm --tag wine-builder32:latest -f Dockerfile.32bit ."
        )
        self.run_shell(cmd)

    def build_runner(self):
        tool = self.var_contool.get()
        name = self.var_runner_name.get() or "LUG-wine-HEAD"
        threads = self.var_threads.get() or "1"

        if not messagebox.askyesno(
            "Lutris-Runner bauen",
            f"Runner '{name}' wird jetzt mit {tool} gebaut. Vorherige Build-Ordner werden geleert. Fortfahren?"
        ):
            return

        base = self.base_dir()
        for d in [
            "build/data64/wine-cfg", "build/data64/build", "build/data64/ccache",
            "build/data32/wine-cfg", "build/data32/build", "build/data32/ccache",
            "build/data32/wine-tools", "build/wine-source",
        ]:
            os.makedirs(os.path.join(base, d), exist_ok=True)

        name_q = shlex.quote(name)
        cmd = (
            f"rm -rf ./build/wine-source/* && "
            f"cp -rf ./workdir/* ./build/wine-source/ && "
            f"rm -rf ./build/{name_q} && mkdir -p ./build/{name_q} && "
            f"find ./build/data32/ccache -size 0 -delete ; "
            f"find ./build/data64/ccache -size 0 -delete ; "
            f"{tool} run --rm -t -v \"$PWD/build\":/build --env build_cores={shlex.quote(threads)} "
            f"--name wine-builder64 wine-builder64:latest ./build64.sh {name_q} && "
            f"{tool} run --rm -t -v \"$PWD/build\":/build --name wine-builder64 "
            f"wine-builder64:latest chown -R $(id -u):$(id -g) /build && "
            f"{tool} run --rm -t -v \"$PWD/build\":/build --env build_cores={shlex.quote(threads)} "
            f"--name wine-builder32 wine-builder32:latest ./build32.sh {name_q} && "
            f"{tool} run --rm -t -v \"$PWD/build\":/build --name wine-builder32 "
            f"wine-builder32:latest chown -R $(id -u):$(id -g) /build && "
            f"cp -r -f ./build/data32/build/* ./build/{name_q}/ && "
            f"cp -r -f ./build/data64/build/* ./build/{name_q}/"
        )
        self.run_shell(cmd, cwd=base)

    def list_images(self):
        tool = self.var_contool.get()
        self.run_shell(f"{tool} image list")


def main():
    app = WSCGui()
    app.mainloop()


if __name__ == "__main__":
    main()