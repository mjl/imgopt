"""--make-droplet: a macOS app to drop images and folders on (AppleScript,
compiled with osacompile)."""

import os
import shlex
import subprocess
import sys
from pathlib import Path

LOG = Path("~/Library/Logs/imgopt-droplet.log").expanduser()

SCRIPT = """\
on open theItems
	set cmd to "{prefix}"
	repeat with f in theItems
		set cmd to cmd & " " & quoted form of POSIX path of f
	end repeat
	set out to do shell script cmd & "{suffix}"
	set summary to paragraph 2 of out
	if paragraph 1 of out is "ok" then
		display notification summary with title "{title}"
	else
		set answer to display dialog "Some files could not be optimized." & return & return & summary buttons {{"Show Log", "OK"}} default button "OK" with icon caution with title "{title}"
		if button returned of answer is "Show Log" then do shell script "open " & quoted form of "{log}"
	end if
end open

on run
	display dialog "Drop images or folders on this icon to optimize them with imgopt{what}." buttons {{"OK"}} default button "OK" with title "{title}"
end run
"""


def command(preset: str | None, config: Path | None, log: Path = LOG) -> tuple[str, str]:
    """The shell command run on the dropped files, before and after them.
    It runs this imgopt installation (its Python), logs to LOG and prints
    "ok" or "failed", then the summary line."""
    args = [sys.executable, "-m", "imgopt"]
    if preset:
        args += ["--preset", preset]
    if config:
        args += ["--config", str(config.resolve())]
    prefix = shlex.join([*args, "--"])
    q = shlex.quote(str(log))
    suffix = (f" > {q} 2>&1 && echo ok || echo failed;"
              f" s=$(grep -E '^([0-9]+ files, |no images found)' {q} | tail -n 1); echo \"${{s:-done}}\"")
    return prefix, suffix


def script(title: str, preset: str | None, config: Path | None, log: Path = LOG) -> str:
    prefix, suffix = command(preset, config, log)
    what = f" (preset {preset})" if preset else ""
    return SCRIPT.format(prefix=_string(prefix), suffix=_string(suffix), title=_string(title),
                         log=_string(str(log)), what=_string(what))


def _string(s: str) -> str:
    """S for inside an AppleScript string literal."""
    return s.replace("\\", "\\\\").replace('"', '\\"')


def make(app: Path, preset: str | None, config: Path | None) -> Path:
    """Create the droplet APP (.app is added if missing); returns its path.
    Raises OSError if it exists or can't be created."""
    if app.suffix != ".app":
        app = app.with_name(app.name + ".app")
    if os.path.lexists(app):
        raise FileExistsError(f"{app} exists, not overwriting")
    proc = subprocess.run(["/usr/bin/osacompile", "-o", str(app)], input=script(app.stem, preset, config),
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise OSError(f"osacompile failed: {proc.stderr.strip()}")
    return app
