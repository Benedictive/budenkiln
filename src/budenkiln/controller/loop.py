"""Temperature control loop; hardware is selected only when instantiated."""
import os
from threading import Thread, Lock
from queue import Empty, Queue
from time import sleep, time

HARDWARE_MODE = os.environ.get("BUDENKILN_HARDWARE", "mock")
if HARDWARE_MODE not in ("mock", "real"):
    raise ValueError("BUDENKILN_HARDWARE must be mock or real")
DEVELOPMENT_MODE = HARDWARE_MODE == "mock"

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
        if DEVELOPMENT_MODE:
            from budenkiln.hardware.mock import MockInterface
            self._io_interface = MockInterface()
        else:
            from budenkiln.hardware.raspberry_pi import HardwareInterface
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

