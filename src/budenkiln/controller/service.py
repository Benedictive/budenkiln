"""Controller process lifecycle and installed entry point."""
import os
import signal
import fcntl
from pathlib import Path
from time import sleep
from .loop import Controller, HARDWARE_MODE, DEVELOPMENT_MODE
from .rpc_server import IpcHandler

_kiln_service = None

class KilnService():
    def __init__(self):
        signal.signal(signal.SIGINT, self.signal_handler)
        signal.signal(signal.SIGTERM, self.signal_handler)

        self._controller = Controller()
        self._controller.daemon = True

        self._ipcHandler = IpcHandler(self)
        self._ipcHandler.daemon = True

        self._shutdown = False
        self._failed = False

    def start(self):
        print("Start Controller Thread")
        self._controller.start()

        print("Start RPC Server")
        self._ipcHandler.start()

        try:
            while not self._shutdown:
                if not self._controller.is_alive() or not self._ipcHandler.is_alive():
                    raise RuntimeError("Controller or RPC thread exited unexpectedly")
                sleep(0.2)
            if self._failed:
                raise RuntimeError("RPC thread failed")
        finally:
            self.shutdown_kiln()
            self._controller.join(timeout=3)
            self._ipcHandler.join(timeout=3)

    def instantiate_rpc(self, request, content):
        methods = {"set_curve": self.set_curve, "get_temp_history": self.get_temp_history,
                   "shutdown_kiln": self.shutdown_kiln, "status": self.status}
        if request not in methods:
            raise ValueError("Unknown controller command")
        return methods[request](content)
    
    def set_curve(self, curve):
        if not isinstance(curve, dict) or len(curve) < 2:
            raise ValueError("A curve requires at least two points")
        normalized = {}
        for key, value in curve.items():
            timestamp = int(key)
            if str(timestamp) != str(key) or timestamp < 0 or type(value) is not int or value < 0:
                raise ValueError("Curve points must be non-negative integers")
            normalized[timestamp] = value
        return self._controller.set_temp_curve(curve=normalized)

    def status(self, content=None):
        return {"controller": self._controller.is_alive(), "hardware": HARDWARE_MODE}

    def get_temp_history(self, content):
        return self._controller.get_temp_history()

    def unknown_member(self, content):
        return False

    def shutdown_kiln(self, content=None) -> None:
        print("Shutdown KilnService")
        self._controller.shutdown()
        self._ipcHandler.shutdown()
        self._shutdown = True

    def signal_handler(self, signum, frame):
        print("SigHandler called with signum: {}".format(signum))
        self._shutdown = True
        
def main():
    global _kiln_service

    print("HARDWARE CONTROLLER")

    # Acquire the singleton lock before initializing GPIO. Both development and
    # production launchers use the same lock path on a given machine.
    default_lock = "/tmp/budenkiln-controller.lock" if DEVELOPMENT_MODE else "/run/budenkiln-controller/controller.lock"
    lock_path = Path(os.environ.get("BUDENKILN_CONTROLLER_LOCK", default_lock))
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _kiln_service = KilnService()
        _kiln_service.start()


if __name__ == "__main__":
    main()
