"""Allowlisted JSON request server owned by the controller process."""
import os
import json
from threading import Thread
from typing import TYPE_CHECKING
import zmq

if TYPE_CHECKING:
    from .service import KilnService

class IpcHandler(Thread):
    def __init__(self, kilnService: "KilnService"):
        self._shutdown = False
        self._kilnService = kilnService
        super(IpcHandler, self).__init__()
        print("Init IPC")

    def run(self):
        print("Run IPC")
        context = zmq.Context()
        socket = context.socket(zmq.REP)
        try:
            endpoint = os.environ.get("BUDENKILN_RPC_ENDPOINT", "tcp://127.0.0.1:5555")
            socket.setsockopt(zmq.LINGER, 0)
            socket.setsockopt(zmq.MAXMSGSIZE, 1024 * 1024)
            socket.bind(endpoint)
            if endpoint.startswith("ipc://"):
                os.chmod(endpoint[len("ipc://"):], 0o660)
            while not self._shutdown:
                if not socket.poll(100):
                    continue
                message = socket.recv()
                try:
                    request, content = self.parse_request(message)
                    reply = {"ok": True, "result": self._kilnService.instantiate_rpc(request, content)}
                except (ValueError, TypeError, OverflowError) as exc:
                    reply = {"ok": False, "error": str(exc)}
                socket.send_json(reply)
        except Exception as ex:
            print("IPC interface failed - shutting down kiln! Exception: {}".format(ex))
            self._kilnService._failed = True
            self._kilnService.shutdown_kiln()
        finally:
            socket.close()
            context.term()
        print("IPC interface terminated.")

    def parse_request(self, message):
        message = json.loads(message)
        if not isinstance(message, list) or len(message) != 2 or not isinstance(message[0], str):
            raise ValueError("Expected [command, content]")
        return message
    
    def shutdown(self):
        print("Shutdown IPC interface")
        self._shutdown = True

