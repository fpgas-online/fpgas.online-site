"""An upload to a board that lets us in and then stops answering ends by itself (issue #50).

Real paramiko against a real ssh server on loopback, which goes silent at the point each test names: a site has three
web workers, and each such upload used to hold one for ever."""

import socket
import threading
import time

import paramiko
import pibup.views
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile

from tests.test_pibup import BITSTREAM, HOST, board, c  # noqa: F401 (fixtures)

SILENT_AT = ("login", "subsystem", "open", "write")


class SilentBoard(paramiko.ServerInterface, paramiko.SFTPServerInterface):
    """Plays the board's sshd and its sftp server; waits on `done` at `silent_at`."""

    silent_at, done = None, None

    def __init__(self, *args):
        pass

    def _maybe_silent(self, where):
        if type(self).silent_at == where:
            type(self).done.wait(30)

    def get_allowed_auths(self, username):
        return "password"

    def check_auth_password(self, username, password):
        self._maybe_silent("login")
        return paramiko.AUTH_SUCCESSFUL

    def check_channel_request(self, kind, chanid):
        return paramiko.OPEN_SUCCEEDED

    def check_channel_subsystem_request(self, channel, name):
        self._maybe_silent("subsystem")
        return super().check_channel_subsystem_request(channel, name)

    def open(self, path, flags, attr):
        self._maybe_silent("open")
        handle = paramiko.SFTPHandle()
        handle.written = 0

        def write(offset, data):
            handle.written += len(data)
            if handle.written > 100_000:
                self._maybe_silent("write")
            return paramiko.SFTP_OK

        handle.write = write
        return handle


@pytest.fixture
def silent_board(monkeypatch):
    SilentBoard.done = threading.Event()
    listener = socket.create_server(("127.0.0.1", 0))
    port = listener.getsockname()[1]
    transports = []

    def serve():
        while True:
            try:
                conn, _ = listener.accept()
            except OSError:
                return
            transport = paramiko.Transport(conn)
            transports.append(transport)
            transport.add_server_key(paramiko.ECDSAKey.generate())
            transport.set_subsystem_handler("sftp", paramiko.SFTPServer, SilentBoard)
            transport.start_server(event=threading.Event(), server=SilentBoard())

    threading.Thread(target=serve, daemon=True).start()
    connect = paramiko.SSHClient.connect
    monkeypatch.setattr(paramiko.SSHClient, "load_system_host_keys", lambda self: None)
    monkeypatch.setattr(paramiko.SSHClient, "connect", lambda self, ip, **kwargs: connect(
        self, "127.0.0.1", port=port, allow_agent=False, look_for_keys=False, **kwargs))
    monkeypatch.setattr(pibup.views, "CONNECT_TIMEOUT", 2)
    monkeypatch.setattr(pibup.views, "STALL_TIMEOUT", 1)
    yield SilentBoard
    SilentBoard.done.set()
    listener.close()
    for transport in transports:
        transport.close()


def upload(client):
    started = time.monotonic()
    answer = client.post(f"/pibup/upload?host={HOST}", {"file": SimpleUploadedFile("blinky.bit", BITSTREAM)})
    return answer, time.monotonic() - started


@pytest.mark.parametrize("silent_at", SILENT_AT)
def test_a_board_that_goes_silent_ends_the_upload_with_a_readable_page(c, board, silent_board, silent_at):  # noqa: F811
    silent_board.silent_at = silent_at
    answer, took = upload(c)
    html = answer.content.decode()
    assert answer.status_code == 502 and took < 8
    assert {"login": "stopped answering, so nothing was uploaded", "subsystem": "nothing was written to the board",
            "open": "nothing was written to the board", "write": "is incomplete and must not be loaded"}[silent_at] in html


def test_a_board_that_answers_gets_the_whole_file(c, board, silent_board):  # noqa: F811
    silent_board.silent_at = None
    assert upload(c)[0].status_code == 302


def test_a_board_that_trickles_does_not_hold_the_upload_for_ever(c, board, silent_board, monkeypatch):  # noqa: F811
    """Every chunk arrives in time, but the whole takes too long."""
    silent_board.silent_at = None
    monkeypatch.setattr(pibup.views, "STALL_TIMEOUT", 5)
    monkeypatch.setattr(pibup.views, "TRANSFER_TIMEOUT", 1)

    def trickle(self, chunk_size=None):
        for _ in range(40):
            time.sleep(0.25)
            yield b"x" * 1000

    monkeypatch.setattr(SimpleUploadedFile, "chunks", trickle)
    monkeypatch.setattr("django.core.files.uploadedfile.InMemoryUploadedFile.chunks", trickle)
    answer, took = upload(c)
    assert answer.status_code == 502 and took < 8
    assert "is incomplete and must not be loaded" in answer.content.decode()
