import os
from threading import Thread, Lock
from queue import Empty, Queue
from time import sleep
from time import time

import zmq
import signal
import json
import fcntl
from pathlib import Path

_hardware_mode = os.environ.get("BUDENKILN_HARDWARE", "mock")
if _hardware_mode not in ("mock", "real"):
    raise ValueError("BUDENKILN_HARDWARE must be mock or real")
_developmentMode = _hardware_mode == "mock"

_kiln_service = None

class Controller(Thread):
    def __init__(self):
        self._input_queue = Queue()
        self._temperature_history = dict()
        self._history_lock = Lock()
        self._shutdown = False
        self._relay_lock = Lock()
        self._loop_duration_s = 1
        self._max_error_duration_s = 60
        super(Controller, self).__init__()
        # Setup Hardware IO
        if _developmentMode:
            from mock_hardware_interface import MockInterface
            self._io_interface = MockInterface()
        else:
            from hardware_interface import HardwareInterface
            self._io_interface = HardwareInterface()

        self.relais_off()

    def set_temp_curve(self, curve):
        print("Set Curve: ", curve)
        self._input_queue.put_nowait(dict(curve))
        return True

    def get_temp_history(self):
        with self._history_lock:
            return dict(self._temperature_history)

    """ TODO Change temp_hist to list of touples instead of dict
    def get_temp_recent_change(self):
        averaging_range = 5
        hist_count = len(self._temperature_history)
        if hist_count == 0:
            return 0
        else:
            limit = max(hist_count, averaging_range)
            for n in range(0, limit-1):
    """

    def relais_off(self):
        with self._relay_lock:
            self._io_interface.set_relais(False)

    def shutdown(self):
        print("Shutdown Controller and Heater Power")
        with self._relay_lock:
            self._shutdown = True
            self._io_interface.set_relais(False)

    def run(self):
        # Start with relais off
        self.relais_off()

        curve = {}
        start_time = time()

        # required for EMI resistance
        thermocouple_error_count=0

        try:
            while True:
                if self._shutdown:
                    print("Stopping control loop!")
                    self.relais_off()
                    break

                sleep(self._loop_duration_s)

                # Check for new input curve
                try:
                    new_curve = self._input_queue.get_nowait()
                    print("GOT", new_curve)
                    curve = new_curve
                    start_time = time()
                    with self._history_lock:
                        self._temperature_history = dict()
                except Empty:
                    pass

                if len(curve) < 2:
                    continue

                # Fetch temperature from probe
                try:
                    measured_temperature = self._io_interface.get_temperature()
                    print("Measured Temperature = {}".format(measured_temperature))
                    thermocouple_error_count=0
                except RuntimeError:
                    # Signal Noise due to EMI will occasionally confuse the MAX31855
                    # Assume actual error if error persists for long duration
                    print("Thermocouple error")
                    thermocouple_error_count+=1
                    if (thermocouple_error_count > (self._max_error_duration_s / self._loop_duration_s)):
                        self.relais_off()
                        raise RuntimeError("Thermocouple short to ground!")
                    continue

                current_second = time() - start_time
                # Log temperature
                with self._history_lock:
                    self._temperature_history[current_second] = measured_temperature

                # Find start and end of current interval
                timestamps = sorted(curve.keys())
                first_point = second_point = list(timestamps)[0]
                for timestamp in timestamps:
                    if current_second >= timestamp:
                        first_point = timestamp
                        # ensures second_point is never before first in case last point in list is reached
                        second_point = timestamp
                    else:
                        second_point = timestamp
                        break

                # Find previous and next target temperature
                first_temp = curve[first_point]
                second_temp = curve[second_point]

                # Interpolate target temperature based on start and end temperature with current time
                points_temp_difference = second_temp - first_temp
                points_time_difference = second_point - first_point
                time_since_first_point = current_second - first_point

                if (points_time_difference > 0):
                    target_temp = first_temp + (points_temp_difference * (time_since_first_point / points_time_difference) )
                else:
                    # Curve is finished. Maintain last temperature setting
                    target_temp = second_temp

                #print(f"First Temp at Time {first_point} = {first_temp}")
                #print(f"Second Temp at Time {second_point} = {second_temp}")
                #print(f"Target Temp at Time {current_second} = {target_temp}")
                absolute_accepted_error = target_temp * 0.01

                if measured_temperature < (target_temp - absolute_accepted_error):
                    with self._relay_lock:
                        if not self._shutdown:
                            self._io_interface.set_relais(True)
                elif measured_temperature > (target_temp + absolute_accepted_error):
                    self.relais_off()

        except:
            # Ensure deactivation of relais on error
            print("control loop terminating - shutting down heater power!")
            self.relais_off()
            raise

        # just for sanity if somehow the loop ends without shutting down the relais
        self.relais_off()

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
        return {"controller": self._controller.is_alive(), "hardware": _hardware_mode}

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
        
class IpcHandler(Thread):
    def __init__(self, kilnService : KilnService):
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

def main():
    global _kiln_service

    print("HARDWARE CONTROLLER")

    # Acquire the singleton lock before initializing GPIO. Both development and
    # production launchers use the same lock path on a given machine.
    default_lock = "/tmp/budenkiln-controller.lock" if _developmentMode else "/run/budenkiln-controller/controller.lock"
    lock_path = Path(os.environ.get("BUDENKILN_CONTROLLER_LOCK", default_lock))
    with lock_path.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        _kiln_service = KilnService()
        _kiln_service.start()


if __name__ == "__main__":
    main()
