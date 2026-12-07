# MAZLABZ RuView app repository

Add this repository in Home Assistant (Settings > Apps > App store > ⋮ > Repositories), then install **RuView**.

## Test

```bash
docker build -t ruview-ha:test ruview
python3 tests/test_app.py ruview-ha:test   # Supervisor emulation + headless Chrome, 26 checks
```
