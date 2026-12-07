# Render a screenshot set

Use Python 3.10 or later. Run these commands from the skill folder.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python scripts/render.py /path/to/your/spec.json /path/to/new-output
```

Copy examples/spec.json to your work folder. Replace the illustrative capture filenames and font path with files on your machine. Choose a new output directory for each run. Each numbered PNG is a listing frame. The review strip shows the five frames side by side for approval.
