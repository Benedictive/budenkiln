"""Bounded controller requests; each request owns and closes its ZMQ socket."""
import os
import time
import zmq


class ControllerUnavailable(RuntimeError):
    pass


def controller_rpc(method, content):
    endpoint = os.environ.get("BUDENKILN_RPC_ENDPOINT", "tcp://127.0.0.1:5555")
    socket = zmq.Context.instance().socket(zmq.REQ)
    timeout = int(os.environ.get("BUDENKILN_RPC_TIMEOUT_MS", "2000"))
    socket.setsockopt(zmq.LINGER, 0)
    socket.setsockopt(zmq.SNDTIMEO, timeout)
    socket.setsockopt(zmq.RCVTIMEO, timeout)
    socket.setsockopt(zmq.IMMEDIATE, 1)
    deadline = time.monotonic() + timeout / 1000
    try:
        socket.connect(endpoint)
        socket.send_json([method, content])
        remaining = max(0, int((deadline - time.monotonic()) * 1000))
        if not socket.poll(remaining):
            raise ControllerUnavailable("Controller unavailable; request was not retried")
        reply = socket.recv_json()
        if not reply.get("ok"):
            raise ControllerUnavailable(reply.get("error", "Controller rejected request"))
        return reply["result"]
    except (zmq.ZMQError, ValueError, KeyError, TypeError) as exc:
        # Never retry commands: a timeout can occur after the action was accepted.
        raise ControllerUnavailable("Controller unavailable; request was not retried") from exc
    finally:
        socket.close(linger=0)
