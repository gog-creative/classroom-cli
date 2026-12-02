import json
import os
import time
from contextlib import contextmanager

from .config import settings

EMPTY = {"courses": {}, "posts": {}, "users": {}, "updated_at": None, "last_full": None,
         # 同期するクラスの ID。None なら全部
         "selected": None,
         # クラスごとの最終取得日時。クラスを指定した問い合わせでは、そのクラスだけ古さを見る
         "synced": {}}


def load() -> dict:
    try:
        with open(settings.data_file, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return json.loads(json.dumps(EMPTY))
    for key, value in EMPTY.items():
        data.setdefault(key, json.loads(json.dumps(value)))
    return data


def save(data: dict) -> None:
    settings.home.mkdir(parents=True, exist_ok=True)
    tmp = settings.data_file.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)
    os.replace(tmp, settings.data_file)


class Busy(RuntimeError):
    pass


@contextmanager
def sync_lock(wait_seconds: float = 0, stale_seconds: float = 1800):
    """取得を同時に1つだけにする。ブラウザのプロファイルは1つの Chrome しか開けないため。
    CLI と MCP サーバーは別のプロセスなので、ファイルで排他する。"""
    settings.home.mkdir(parents=True, exist_ok=True)
    path = settings.lock_file
    deadline = time.monotonic() + wait_seconds
    while True:
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            break
        except FileExistsError:
            try:
                # 落ちたプロセスが残した錠前は、古ければ外す
                if time.time() - path.stat().st_mtime > stale_seconds:
                    path.unlink(missing_ok=True)
                    continue
            except FileNotFoundError:
                continue
            if time.monotonic() >= deadline:
                raise Busy("ほかの classroom コマンドが取得中です。終わってからもう一度試してください。")
            time.sleep(1)
    try:
        yield
    finally:
        path.unlink(missing_ok=True)
