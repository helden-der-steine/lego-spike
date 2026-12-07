# LEGO SPIKE Prime - Agentic Robot (Pybricks Edition)

This project runs a multi-robot **SIR (Susceptible–Infected–Recovered) agent-based simulation** on LEGO SPIKE Prime hubs using **Pybricks firmware** and **100% connectionless Bluetooth Low Energy (BLE) broadcasts** (up to 10 robots, IDs `1..10`).

## 1. Local Environment Setup (`uv`)

This repository uses **[uv](https://docs.astral.sh/uv/)** to manage Python and dependencies ([pyproject.toml](pyproject.toml) + `uv.lock`).

### Installing `uv` (if not already installed)

- **Windows (PowerShell)**:
  ```powershell
  powershell -ExecutionPolicy ByPass -c "irm https://astral.sh/uv/install.ps1 | iex"
  ```
  *(Or via `winget`: `winget install --id=astral-sh.uv -e`)*
- **macOS / Linux**:
  ```bash
  curl -LsSf https://astral.sh/uv/install.sh | sh
  ```
- **Official documentation**: [Astral `uv` Installation Guide](https://docs.astral.sh/uv/getting-started/installation/)

Restart your terminal after installation so `uv` is on your `PATH`, then create the `.venv` virtual environment and install all project dependencies (`bleak`, `pybricksdev`, and Pybricks API stubs):

```powershell
# Recommended on Windows (creates/syncs .venv via uv)
.\venv.ps1

# Or run uv directly
uv sync
```

## 2. Hub Hardware & Firmware Setup

1. **Flash Pybricks Firmware** on each SPIKE Prime hub via **[https://beta.pybricks.com/](https://beta.pybricks.com/)** (Settings $\to$ *Install Pybricks firmware*).
2. **Name each hub** `Held-1`, `Held-2`, ..., `Held-10` during firmware installation (or in Pybricks settings).
   - `src/run_robot.py` (via `src/robot/controller.py`) reads the hub's Bluetooth name at startup and automatically maps the number (`1..10`) to its entry in `[robots]` (in `config.toml`) and its BLE telemetry channel.
3. **Hardware Ports** (configured in [config.toml](config.toml) and mapped in [src/robot/hardware.py](src/robot/hardware.py)):
   - `Port.A`: Ultrasonic / Distance Sensor
   - `Port.B`: Color Sensor
   - `Port.C`: Left Drive Motor
   - `Port.D`: Right Drive Motor

## 3. Configure Robots (Optional)

Per-robot parameters (`agent_type`, `initial_infected`, `vaccinated`), SIR rules, navigation tuning, hardware ports/HSV thresholds, and host timeouts are defined centrally in [config.toml](config.toml) (used live by the host PC and synced into `src/shared/generated_config.py` for the hubs on deploy):

- `agent_type`: `"A"` rotates clockwise when turning away from edges/obstacles, `"B"` rotates counter-clockwise (robots can move freely into any adjacent zone).
- `initial_infected`: `true` starts as `"I"` (Red), `false` starts as `"S"` (Blue).
- `vaccinated`: `false` (or `true`, formatted as `"No"` / `"Yes"` in logs).

## 4. Deploy Scripts to All Robots (`deploy.ps1` / `deploy.sh`)

To upload and start `src/run_robot.py` on the robots in parallel, make sure the hubs are **turned on** and **not connected to the browser**, then run [deploy.ps1](deploy.ps1) (PowerShell) or [deploy.sh](deploy.sh) (Bash). Pass `-Sequential` (PowerShell) or `--sequential` (Bash) to deploy one hub at a time:

```powershell
.\deploy.ps1
# or sequential deployment:
.\deploy.ps1 -Sequential
```

What it does:
- Runs [venv.ps1](venv.ps1) to ensure `.venv` is created and synced via `uv`, then uses `.venv\Scripts\pybricksdev.exe`.
- Syncs [config.toml](config.toml) into `src/shared/generated_config.py` via `python -m host.config_sync`.
- Connects over BLE to `Held-1` through `Held-10`, uploads [src/run_robot.py](src/run_robot.py) with `--no-wait`, starts it in **Standby mode**, and disconnects to move on to the next hub.
- Prints a deployment summary and a ready-to-run retry command if any hub failed.

### Useful Options

```powershell
# Deploy only to specific robot IDs (e.g., 1, 2, 3)
.\deploy.ps1 -RobotIds 1,2,3

# Deploy a different script or custom hub name prefix
.\deploy.ps1 -ScriptPath src\run_color_sensor_logger.py -RobotIds 1 -HubNamePrefix "Held-"
```

Once deployed, each robot displays its centered SIR icon (`S`, `I`, `R`, or `V`), sets its status light to **Orange**, broadcasts `"STANDBY"` on its own channel (`ROBOT_ID`), and listens on **BLE Channel `0`**.

## 5. Run Experiments (`python -m host`)

No BLE GATT connections or pairing are used during experiments:
- **Laptop $\to$ Robots (Channel `0`)**: Broadcasts `START` with the active scenario code (`(1, scenario_code)`) and `STOP` (`2`) via Windows WinRT `BluetoothLEAdvertisementPublisher` (`0x0397` LEGO Manufacturer Data). Switching `[simulation].scenario` only requires restarting the host (or using `scenario <name>` in the host CLI) — no robot re-deploy is needed unless you change scenario parameters or robot settings.
- **Robots $\to$ Laptop (Channels `1..10`)**: Each robot broadcasts Standby heartbeats and telemetry (`5.0 s` periodic samples plus `Start`, `change_zone`, `Infection`, `Recovery`, `Death`, and `Vaccination` events) on its own channel (`ROBOT_ID`).

### Start the Central Hub (Windows)

```powershell
uv run python -m host
```

### Terminal Commands

| Command | Action |
| :--- | :--- |
| `s` or `ENTER` | Broadcast `START` + active scenario on Channel `0` — all robots apply the scenario, reset timers to `0.0 s`, beep, and start driving |
| `x` or `q` | Broadcast `STOP` on Channel `0` — halts all robots and saves the run |
| `scenario <name>` | Switch active scenario between runs (`default`, `deadly_illness`, `lockdown`, `re_infection`, `vaccination`) without restarting or re-deploying |
| `status` | Show detected Standby robots and current run statistics |
| `save` | Immediately save buffered telemetry to JSON |
| `help` | Show command menu |
| `exit` | Quit Central Hub |

Runs are automatically saved to `logs/run_XX_YYYYMMDD_HHMMSS.json` on `STOP`, when all infected robots have recovered (`5.0 s` confirmation), or after `15.0 s` of telemetry inactivity.

## 6. Simulation Rules, Tests & Repository Files

- **SIR Parameters** ([config.toml](config.toml)):
  - **Infection**: `30 s` (`30000 ms`) co-location in the same valid color zone with an `"I"` robot, then `5%` probability per second.
  - **Recovery**: `"I"` $\to$ `"R"` after `120 s` (`120000 ms`).
  - **Auto-End**: Host stops the simulation automatically after `5 s` (`5000 ms`) with zero infected robots remaining.
- **Offline Tests**:
  ```powershell
  uv run python -m unittest discover -s src/test -p "test_*.py"
  ```
- **Repository Structure**:
  - [config.toml](config.toml) — Central experiment, robot roster, navigation, hardware, and host configuration.
  - [pyproject.toml](pyproject.toml) — `uv` project configuration and Python dependencies.
  - [deploy.ps1](deploy.ps1) / [deploy.sh](deploy.sh) — Syncs `config.toml` and deploys hub scripts via BLE to `Held-1`..`Held-10` (parallel by default; `-Sequential` / `--sequential` for one hub at a time).
  - [venv.ps1](venv.ps1) — Creates/syncs `.venv` via `uv` (installs `src/` packages in editable mode via `pyproject.toml`).
  - `src/` — All Python source code:
    - [src/run_robot.py](src/run_robot.py) — Pybricks hub entrypoint (runs `robot/controller.py` so `pybricksdev` bundles `robot/` and `shared/`).
    - [src/run_color_sensor_logger.py](src/run_color_sensor_logger.py) — Pybricks diagnostic entrypoint to inspect live `ColorSensor` HSV values over zones.
    - `src/shared/` — MicroPython- & host-compatible config loader ([sim_config.py](src/shared/sim_config.py)), schema validator ([config_schema.py](src/shared/config_schema.py)), and BLE protocol ([protocol.py](src/shared/protocol.py)).
    - `src/robot/` — Pybricks hub modules: [hardware.py](src/robot/hardware.py), [navigation.py](src/robot/navigation.py), [sir_simulation.py](src/robot/sir_simulation.py), and [controller.py](src/robot/controller.py).
    - `src/host/` — Host PC package (`uv run python -m host`): [__main__.py](src/host/__main__.py), [central_hub.py](src/host/central_hub.py), [ble_codec.py](src/host/ble_codec.py), [ble_broadcaster.py](src/host/ble_broadcaster.py), [config_sync.py](src/host/config_sync.py), and [log_saver.py](src/host/log_saver.py) (`uv run python -m host.log_saver`).
    - `src/test/` — Offline unit tests ([test_simulation_offline.py](src/test/test_simulation_offline.py)).
