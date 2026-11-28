"""Личная статистика пользователя: сколько предметов какого материала он сдал."""
import json
from pathlib import Path

STATS_FILE = Path(__file__).parent / "data" / "stats.json"


def _load() -> dict:
    if STATS_FILE.exists():
        try:
            return json.loads(STATS_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {}
    return {}


def _save(data: dict) -> None:
    STATS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")


def add(user_id: int, material_ids: list[str]) -> None:
    """Записывает сданные предметы (по одному на каждый id в списке)."""
    data = _load()
    user = data.setdefault(str(user_id), {})
    for mid in material_ids:
        user[mid] = user.get(mid, 0) + 1
    _save(data)


def get(user_id: int) -> dict[str, int]:
    return _load().get(str(user_id), {})
