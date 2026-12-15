# United SFO aircraft assignment dashboard

Start the local dashboard from the project directory in PowerShell using a Python environment with a working Gurobi license.

```powershell
python -m pip install -r requirements-web.txt
python -B -m uvicorn web_app:app --host 127.0.0.1 --port 8000 --ws none
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000), adjust the scenario settings, and select **Run optimization**. Each completed run stays in the comparison table until the page is refreshed or closed. Select a scenario to reopen its details.

**Fixed frequency** preserves each route’s historical flight count and applies the passenger coverage target per route. **Flexible frequency** permits flight counts to change and applies the passenger coverage target across the selected network. Freight targets apply per route in both modes. Expected freight is a proxy based on historical freight carried per flight.

The dashboard calls the existing optimizer using the July 2025 data. It uses the solver’s 25-second limit and shows any validated schedule with its reported MIP gap. Costs are estimated direct aircraft operating costs in US dollars. The historical baseline is calculated for the same set of routes as each scenario.

## Header image

The decorative airport header was generated with the built-in ImageGen tool. [Header image](../web/airport-header.png)

> Use case: photorealistic-natural. Asset: panoramic background photograph for the shallow header of an aviation optimization dashboard about United's SFO domestic network. Photorealistic aerial view inspired by San Francisco International Airport, with dark blue San Francisco Bay, a coastal runway and taxiway, a few small white passenger jets and terminal gates along the far right. Editorial aviation photography just before blue hour with subdued cool sky, desaturated blue and indigo grading, only a little warm light at the terminal. Wide landscape, put the runway and recognizable airport activity in the middle-right, keep the left half visually quiet with deep navy bay for a legible overlaid interface heading. Compose the main airport details across the middle horizontal band so it works cropped to a 6:1 strip. No text, labels, watermarks, emblems or airline logos.
