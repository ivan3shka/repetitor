"""Скачать программу Tailwind для Dockerfile и сверить контрольную сумму.

Версию менять вместе с суммами: они на странице выпуска, файл sha256sums.txt.
Чужой или битый файл сумму не пройдёт, и сборка остановится.
"""

import hashlib
import platform
import sys
import urllib.request
from pathlib import Path

VERSION = "3.4.19"
BUILDS = {
    "x86_64": ("x64", "4af3198c015616ea7d6617974ec3d70d987ecc00c1ca8463b0a30fd65cc7c06e"),
    "aarch64": ("arm64", "e5b2d27694daa80cc52ec29553ba2c6bd43d86bd51a9d633ed24058b9c05a676"),
}

name, expected = BUILDS[platform.machine()]
url = (
    "https://github.com/tailwindlabs/tailwindcss/releases/download/"
    f"v{VERSION}/tailwindcss-linux-{name}"
)
with urllib.request.urlopen(url, timeout=120) as response:
    program = response.read()

actual = hashlib.sha256(program).hexdigest()
if actual != expected:
    sys.exit(f"Tailwind {VERSION}: сумма не сошлась, ждали {expected}, пришло {actual}")

target = Path(sys.argv[1])
target.write_bytes(program)
target.chmod(0o755)
