import os
import tomllib
from pathlib import Path

# A released copy of the code runs from its own folder, so it has to be told where your files are.
ROOT = Path(os.environ.get("APPLIER_HOME") or Path(__file__).resolve().parent.parent)
NEEDED = {
    "run": ["mode", "daily_limit", "max_prepared_per_run", "send_unread"],
    "jobs": ["feed", "sites", "roles", "seasons", "include_places", "exclude_companies", "exclude_title_words", "max_age_days", "again_after_days", "ask_after_per_company"],
    "ai": ["backend", "model", "effort"],
    "notes": ["list", "embeddings"],
}


class Settings:
    def __init__(self, root=ROOT):
        self.root = Path(root)
        self.raw = tomllib.loads((self.root / "settings.toml").read_text())
        mine = self.root / "private" / "settings.toml"   # your own choices, kept out of git
        for part, values in (tomllib.loads(mine.read_text()) if mine.exists() else {}).items():
            self.raw.setdefault(part, {}).update(values)
        missing = [f"{part}.{key}" for part, keys in NEEDED.items() for key in keys if key not in self.raw.get(part, {})]
        if missing:
            raise SystemExit("settings.toml is missing: " + ", ".join(missing))
        if self["run"]["mode"] not in ("practice", "auto"):
            raise SystemExit('settings.toml: mode has to be "practice" or "auto"')
        self.private = self.root / "private"
        self.data = self.root / "data"

    def __getitem__(self, section):
        return self.raw[section]

    def profile(self):
        path = self.private / "profile.toml"
        if not path.exists():
            raise SystemExit("No profile yet. Copy profile.example.toml to private/profile.toml and fill it in.")
        return tomllib.loads(path.read_text())

    def note_files(self):
        listing = self.root / self["notes"]["list"]
        if not listing.exists():
            return []
        files = []
        for line in listing.read_text().splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            path = Path(line).expanduser()
            if path.is_dir():
                files += sorted(p for p in path.rglob("*") if p.suffix in (".md", ".txt"))
            elif path.exists():
                files.append(path)
        return files
