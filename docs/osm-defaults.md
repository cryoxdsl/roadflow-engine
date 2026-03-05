# OSM Defaults

When OSM tags are missing:

- `capacity_vph = lanes * capacity_per_lane`
- `capacity_per_lane = 900 vph` (configurable in `sim/defaults.py`)

Defaults by `highway` type:

- motorway: speed 100 kph, lanes 2
- trunk: speed 80 kph, lanes 2
- primary: speed 60 kph, lanes 2
- secondary: speed 50 kph, lanes 1
- tertiary: speed 40 kph, lanes 1
- residential: speed 30 kph, lanes 1
- service: speed 20 kph, lanes 1
