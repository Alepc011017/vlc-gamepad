"""Tests del latido de pausa (configurador como escritor)."""

from __future__ import annotations

import json
import time
from pathlib import Path

from vlcgamepad_configurador import configdir, pause


def test_write_and_read(tmp_path):
    before = pause.epoch_ms()
    path = pause.write_pause_atomic(tmp_path)
    assert path == configdir.pause_path(tmp_path)
    assert path.exists()
    ts = pause.read_pause(tmp_path)
    assert ts is not None and before <= ts <= pause.epoch_ms() + 50
    # contenido JSON estricto
    data = json.loads(path.read_text())
    assert set(data.keys()) == {"ts"}
    assert isinstance(data["ts"], int)


def test_write_atomic_no_tmp_left(tmp_path):
    pause.write_pause_atomic(tmp_path)
    assert list(tmp_path.rglob("*.tmp")) == []


def test_clear(tmp_path):
    pause.write_pause_atomic(tmp_path)
    assert configdir.pause_path(tmp_path).exists()
    pause.clear_pause(tmp_path)
    assert not configdir.pause_path(tmp_path).exists()
    # idempotente
    pause.clear_pause(tmp_path)


def test_read_missing(tmp_path):
    assert pause.read_pause(tmp_path) is None


def test_heartbeat_lifecycle(tmp_path):
    hb = pause.PauseHeartbeat(tmp_path)
    hb.start()
    assert configdir.pause_path(tmp_path).exists()
    ts1 = pause.read_pause(tmp_path)
    time.sleep(0.01)
    hb.beat()
    ts2 = pause.read_pause(tmp_path)
    assert ts2 >= ts1
    hb.stop()
    assert not configdir.pause_path(tmp_path).exists()


def test_heartbeat_inactive_beat_noop(tmp_path):
    hb = pause.PauseHeartbeat(tmp_path)
    hb.beat()  # sin start()
    assert not configdir.pause_path(tmp_path).exists()