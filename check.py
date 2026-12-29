"""Проверка перед загрузкой на хостинг: склеивает bot.py и parts/ и проверяет синтаксис и имена."""
import ast
import subprocess
import sys
import tempfile
from pathlib import Path

root = Path(__file__).resolve().parent
main = (root / "bot.py").read_text(encoding="utf-8")
head, tail = main.split("# ───────────────────────────── части бота", 1)
tail = tail.split("\nload_parts()\n", 1)[1]
start = main.index("PARTS = [")
names = ast.literal_eval(main[start + len("PARTS = "):main.index("\n]\n", start) + 2])
full = head + "".join((root / "parts" / f"{n}.py").read_text(encoding="utf-8") for n in names) + tail
ast.parse(full, feature_version=(3, 9))
with tempfile.TemporaryDirectory() as tmp:
    target = Path(tmp) / "full.py"
    target.write_text(full, encoding="utf-8")
    sys.exit(subprocess.call([sys.executable, "-m", "pyflakes", str(target)]))
