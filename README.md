# MAZLABZ RuView app repository

In Home Assistant go to Settings > Apps > App store > ⋮ > Repositories, add

```
https://github.com/thotsl4yer69/RuView#ha-app
```

then install **RuView**. The `#ha-app` suffix selects this branch; the app is built on the HA host from `ruview/Dockerfile`.

## Test

```bash
docker build -t ruview-ha:test ruview
python3 tests/test_app.py ruview-ha:test   # Supervisor emulation + headless Chrome, 26 checks
```
