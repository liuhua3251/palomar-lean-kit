"""palomar-lean-kit: a low-memory Lean 4 workflow for the Palomar Registry.

Scaffold Palomar-ready repositories, run the registry's checks locally on small
machines, and drive the official no-browser submission protocol.
"""

__version__ = "0.2.0"

PALOMAR_SUBMIT_URL = "https://submit.palomar-registry.org"
PALOMAR_DATA_URL = "https://data.palomar-registry.org"
PALOMAR_MIN_TOOLCHAIN = "v4.35.0-rc2"
# PalomarRegistry/PalomarSubmission commit used for the reusable preflight workflow.
PALOMAR_PIPELINE_COMMIT = "351a8fde2398f75215fc3e4ada37061d0ef4f151"
STANDARD_AXIOMS = ("propext", "Classical.choice", "Quot.sound")
