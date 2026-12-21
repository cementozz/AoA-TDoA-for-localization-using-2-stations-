"""Start the GUI:  python -m doa_app  [--simulator]"""

import argparse
import sys


def main():
    ap = argparse.ArgumentParser(description="Two-antenna RSPduo Direction-of-Arrival GUI")
    ap.add_argument("--simulator", action="store_true", help="start with the simulator selected")
    args = ap.parse_args()

    from pyqtgraph.Qt import QtWidgets
    from .config import Config
    from .gui import theme
    from .gui.main_window import MainWindow

    cfg = Config.load()
    if args.simulator:
        cfg.source = "simulator"
    app = QtWidgets.QApplication(sys.argv)
    theme.apply(app)
    w = MainWindow(cfg)
    w.show()
    sys.exit(app.exec_() if hasattr(app, "exec_") else app.exec())


if __name__ == "__main__":
    main()
