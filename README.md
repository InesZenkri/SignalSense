# micro-epsilon-copilot

Prototype for the Micro-Epsilon Hackathon 2026 (Hochschule Landshut): an AI layer on top of Micro-Epsilon sensor data.

Status: early setup. Reading measurements works in tests only. It has not been run on the hardware yet.

## Hardware

Demo case: induSENSOR controller MSC7401, an inductive DTA sensor (the case contents list says DTA-3G8; check the label), power supply PS2401 and the IF7001 USB/RS485 converter.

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
- `src/dresden_clustering.py`, `tests/test_dresden_clustering.py`, `docs/dresden-experiment.md`: held-out clustering check on public TU Dresden temperature recordings (Baumer sensors, not Micro-Epsilon). Exploratory, see the document for limits.
- `src/dresden_novelty.py`, `tests/test_dresden_novelty.py`, `docs/dresden-novelty.md`: leave-one-temperature-level-out check on the same recording. Exploratory, see the document for limits.
- `src/dresden_timeline.py`, `viewer/timeline_template.html`, `tests/test_dresden_timeline.py`: standalone timeline of a Dresden recording with the exploratory cluster assignments (`python src/dresden_timeline.py <data_dir>`, then open `results/timeline/timeline.html`). Baumer sensors, not Micro-Epsilon.
- Pattern review in the timeline viewer: select a window, name its pattern, notes kept in the browser (see `docs/dresden-timeline.md`).
