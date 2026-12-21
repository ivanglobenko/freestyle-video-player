"""Write the GitHub Release description: which installer to download for each platform.

Usage: python tools/release_notes.py VERSION RELEASE_DIR OUTPUT.md
"""

import sys
from pathlib import Path

# (title, text the file name contains, its ending)
ROWS = (
    ("Windows 10/11 x64", "-windows-x64", "-setup.exe"),
    ("macOS Apple Silicon (M1 и новее)", "-macos-arm64", ".dmg"),
    ("Linux x64 (Ubuntu 24.04+, .deb)", "_amd64", ".deb"),
    ("Linux x64 (архив .tar.gz)", "-linux-x86_64", ".tar.gz"),
)


def find(names, part, ending, offline):
    for name in names:
        if part in name and name.endswith(ending) and ("offline" in name) == offline:
            return name
    return None


def notes(version, names, repository="ivanglobenko/freestyle-video-player"):
    base = f"https://github.com/{repository}/releases/download/v{version}/"
    link = lambda name: f"[{name}]({base}{name})" if name else "—"
    lines = [f"# Freestyle Video Player {version}", "",
             "| Платформа | Обычный установщик | Полный, без интернета |", "|---|---|---|"]
    for title, part, ending in ROWS:
        lite_name = find(names, part, ending, offline=False)
        offline_name = find(names, part, ending, offline=True)
        if lite_name or offline_name:
            lines.append(f"| {title} | {link(lite_name)} | {link(offline_name)} |")
    lines += ["",
              "**Обычный** установщик меньше: модели распознавания речи и анализа видео скачиваются "
              "из приложения (**Настройки → Модели…**), когда понадобятся. **Полный** уже содержит их "
              "и работает без интернета.",
              "",
              "Контрольные суммы — в `SHA256SUMS.txt`. Что нового — в "
              f"[README](https://github.com/{repository}/blob/v{version}/README.md)."]
    return "\n".join(lines) + "\n"


def main(argv=None):
    version, folder, output = (argv or sys.argv[1:])
    names = sorted(path.name for path in Path(folder).iterdir() if path.is_file())
    Path(output).write_text(notes(version, names), encoding="utf-8")


if __name__ == "__main__":
    main()
