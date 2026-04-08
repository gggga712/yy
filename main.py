import threading
import os
import signal
import subprocess
import server
import bot


def free_port(port: int):
    try:
        result = subprocess.check_output(["lsof", "-ti", f":{port}"])
        for pid in result.decode().split():
            os.kill(int(pid), signal.SIGKILL)
    except Exception:
        pass


def run_flask():
    free_port(5000)
    server.run()


def run_discord():
    bot.bot.run(bot.TOKEN)


if __name__ == "__main__":
    t = threading.Thread(target=run_flask, daemon=True)
    t.start()
    run_discord()

# MADE BY DAI VIET
