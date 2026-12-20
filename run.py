"""
Start here:   py run.py

A simple menu for everything in SafeGuard - starting the monitor, registering people
by face, and the small admin tasks (list/rename/gallery) that actually live in the
face_recognition_system project next door, but are handy to reach from here too.

Anything after run.py goes straight to the monitor, e.g.  py run.py --headless
(this is unchanged - start_safeguard.bat and your existing habits still work).
"""
import importlib.util
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
os.chdir(HERE)                      # works no matter which folder you start it from


def ask(prompt: str) -> str:
    try:
        return input(prompt).strip()
    except EOFError:
        return ""


def run_here(*args: str) -> None:
    """Runs one of SafeGuard's own scripts with the same Python that started this menu."""
    try:
        subprocess.run([sys.executable, *args])
    except KeyboardInterrupt:
        pass                        # Ctrl+C stops the script, not the menu


def face_project_dir() -> Path:
    cfg_path = HERE / "config.json"
    project_dir = "../face_recognition_system"
    if cfg_path.exists():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            project_dir = data.get("face_id", {}).get("project_dir", project_dir)
        except (OSError, json.JSONDecodeError):
            pass
    return (HERE / project_dir).resolve()


def run_in_face_project(*args: str) -> None:
    """Runs a face_recognition_system script (face_id.py list/gallery/rename/...)
    from ITS folder, since it expects to find faces.db and snapshots/ next to itself."""
    project_dir = face_project_dir()
    script = project_dir / "face_id.py"
    if not script.exists():
        print(f"\nCan't find face_recognition_system at {project_dir}")
        print("Check face_id.project_dir in config.json.")
        return
    try:
        subprocess.run([sys.executable, str(script), *args], cwd=str(project_dir))
    except KeyboardInterrupt:
        pass


def missing_packages() -> list[str]:
    need = {"ultralytics": "ultralytics", "cv2": "opencv-python",
            "serial": "pyserial", "pyttsx3": "pyttsx3"}
    return [pkg for mod, pkg in need.items() if importlib.util.find_spec(mod) is None]


def install() -> None:
    run_here("-m", "pip", "install", "-r", "requirements.txt")


def check_install() -> bool:
    missing = missing_packages()
    if not missing:
        return True
    print(f"\nSome packages are not installed yet: {', '.join(missing)}")
    if ask("Install them now? [Y/n] ").lower() in ("", "y", "yes"):
        install()
        return not missing_packages()
    return False


def start_monitor(*extra: str) -> None:
    run_here("-m", "safeguard", *extra)


def register() -> None:
    name = ask("Name of the person to register: ")
    if name:
        run_here("register_person.py", name)


def rename() -> None:
    run_in_face_project("list")
    code = ask("\nCode to rename (e.g. V0003 or P0001): ")
    name = ask("New name: ") if code else ""
    if code and name:
        run_in_face_project("rename", code, name)


MENU = [
    ("Start the room monitor",                        lambda: start_monitor()),
    ("Start the room monitor - no window (dashboard)", lambda: start_monitor("--headless")),
    ("Register a person (webcam)",                     register),
    ("List everyone registered",                       lambda: run_in_face_project("list")),
    ("Picture sheet of all faces",                      lambda: run_in_face_project("gallery")),
    ("Give a code a name",                              rename),
    ("Mark/name zones (bed, desk, sofa...)",            lambda: start_monitor("--zones")),
    ("Behaviour report (time per area/activity)",       lambda: run_here("behavior_report.py")),
    ("Send a test Telegram message",                   lambda: start_monitor("--test-telegram")),
    ("Install / update the required packages",         install),
]


def main() -> None:
    if len(sys.argv) > 1:            # e.g. run.py --headless -> monitor with those options
        if check_install():
            start_monitor(*sys.argv[1:])
        return

    while True:
        print("\n=== SafeGuard ===")
        for i, (label, _) in enumerate(MENU, 1):
            print(f"  {i}. {label}")
        print("  0. Quit")
        choice = ask("Choose a number: ")
        if choice in ("0", "q", "Q", ""):
            break
        if not choice.isdigit() or not 1 <= int(choice) <= len(MENU):
            print("Please type one of the numbers above.")
            continue
        label, action = MENU[int(choice) - 1]
        if action is not install and not check_install():
            continue
        action()


if __name__ == "__main__":
    main()
