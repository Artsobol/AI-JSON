"""Запустить локальный стенд и открыть браузер после старта сервера."""

from pathlib import Path
import socket
import threading
import time
import webbrowser

import uvicorn


def run():
    address = '127.0.0.1'
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        try:
            listener.bind((address, 8000))
        except OSError:
            listener.bind((address, 0))
        port = listener.getsockname()[1]
        url = f'http://{address}:{port}/'
        print(f'AI JSON Schema Generator: {url}', flush=True)
        config = uvicorn.Config('app.main:app', host=address, port=port, log_level='info',
                                env_file=None)
        server = uvicorn.Server(config)

        def open_when_ready():
            while not server.started and not server.should_exit:
                time.sleep(0.1)
            if server.started and not server.should_exit:
                webbrowser.open(url)

        threading.Thread(target=open_when_ready, daemon=True).start()
        server.run(sockets=[listener])


if __name__ == '__main__':
    run()
