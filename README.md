# micro-epsilon-copilot

Prototype for the Micro-Epsilon Hackathon 2026 (Hochschule Landshut): an AI layer on top of Micro-Epsilon sensor data.

Status: early setup. Reading measurements works in tests only. It has not been run on the hardware yet.

## Hardware

Demo case: induSENSOR controller MSC7401, an inductive DTA sensor (the case contents list says DTA-3G8; check the label), power supply PS2401 and the IF7001 USB/RS485 converter.

## Physical setup (from the case booklet, section 3.2)

1. Take the upper inlay out of the case and put it next to the case.
2. Take the micrometer screw and the sensor out of the inlay. The controller can stay in the inlay.
3. Mount the sensor on the holder bracket of the micrometer screw. The slot in the holder on the sensor must point straight up. Connect the PC by USB and connect the power supply.

The micrometer screw is the target. It travels 25 mm, so fix the sensor so the screw has enough free space in both directions. That is the travel of the screw, not the measuring range of the sensor. Use the micrometer screw as the measured object and read values in a tool, or connect the analog output to a multimeter.

Micrometer buttons: "ON/OFF...SET": short press = on/off, long press = zero. "ABS...in/mm": short press = absolute/relative, long press = switch inch/mm.

Install the IF7001 driver with administrator rights before connecting. The booklet opens Micro-Epsilon sensorTOOL for the first PC connection (installed beforehand, also on the supplied USB stick or the website).

## Read measurements

`src/read_measurements.py` polls the controller over RS485 and writes a CSV. It sends only the documented "Get Measuring Value" request and never changes controller settings. The protocol is described in the MSC7xxx operating instructions, appendix A4: https://www.micro-epsilon.com/fileadmin/download/manuals/man--induSENSOR-MSC7xxx--en.pdf

1. Install the IF7001 driver (https://www.micro-epsilon.de/fileadmin/download/software/IF7001driver.zip, run `DriverInstaller.exe` as administrator). The IF7001 sheet lists Windows only.
2. Connect the controller, power supply and IF7001, and find the COM port in Device Manager.
3. Set up the controller once with Micro-Epsilon sensorTOOL (sensor type, output, address): https://www.micro-epsilon.com/service/software-sensorintegration/sensortool/
4. Create a virtual environment and install the requirement (Windows PowerShell shown):

   ```
   python -m venv .venv
   .venv\Scripts\activate
   python -m pip install -r requirements.txt
   ```

5. Run it with the controller address from sensorTOOL:

   ```
   python src/read_measurements.py COM5 --address 3 --seconds 10
   ```

   COM5 and address 3 are placeholders. The address is required; there is no default.

The CSV has the unscaled value (volts) and the scaled value. The manual says a scaled value of 0 can mean the controller has not been set up. A real reading of 0 is also possible.

## Configuration

Configuring the controller from code is not implemented. Use sensorTOOL for settings (sensor type, scaling, zero point, address). The manual's digital interface documents only identification, address change, reset and reading a value.

## Tests

```
python -m unittest discover -s tests -v
```

They cover the request bytes, the manual's example reply, checksum errors, wrong addresses and partial replies, using a fake serial port. They do not test the hardware.

## Layout

- `src/msc7401.py`: request and reply handling.
- `src/read_measurements.py`: command line reader.
- `tests/test_msc7401.py`: unit tests.
