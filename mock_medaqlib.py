import math
import random
import time


class MockSensorInstance:

  def __init__(self, sensor_name: str):
    self.sensor_name = sensor_name
    self.params = {"SP_Measrate": 2.0}  # Default 2 kHz
    self.is_open = False
    self.last_read = time.time()
    self.inject_defect_until = 0.0

  def SetParameters(self, param_block: str):
    for line in param_block.strip().splitlines():
      if "=" in line:
        k, v = line.strip().split("=", 1)
        self.params[k] = v

  def SetParameterDouble(self, key: str, val: float):
    self.params[key] = val

  def ExecSCmd(self, cmd: str):
    return 0

  def OpenSensor(self):
    self.is_open = True
    self.last_read = time.time()
    return 0

  def DataAvail(self) -> int:
    if not self.is_open:
      return 0
    elapsed = time.time() - self.last_read
    rate_hz = float(self.params.get("SP_Measrate", 2.0)) * 1000
    return int(elapsed * rate_hz)

  def TransferData(self, count: int) -> list[float]:
    self.last_read = time.time()
    now = time.time()
    samples = []
    for i in range(min(count, 200)):
      base = 10.000 + 0.012 * math.sin(now * 6 + i * 0.05)
      noise = random.uniform(-0.002, 0.002)
      defect = 0.120 if now < self.inject_defect_until else 0.0
      samples.append(round(base + noise + defect, 5))
    return samples

  def CloseSensor(self):
    self.is_open = False

  def ReleaseSensorInstance(self):
    pass


class MockMEDAQLib:

  @staticmethod
  def CreateSensorInstByName(name: str):
    return MockSensorInstance(name)