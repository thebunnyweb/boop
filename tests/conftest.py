import os

# never scan the machine running the tests (boop starts a background folder index otherwise)
os.environ["BOOP_NO_INDEX"] = "1"
# no interactive panel in tests: a Windows CI runner has a console, and a test waiting for a keypress hangs for hours
os.environ["BOOP_NO_TTY"] = "1"
