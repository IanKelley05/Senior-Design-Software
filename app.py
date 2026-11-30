"""Run the local RHIT dashboard with: python app.py."""

from rhit import create_app
from rhit.reception import run_local

# set up the website first
app = create_app()

if __name__ == "__main__":
    # start the website and the udp listener together
    run_local(app)
