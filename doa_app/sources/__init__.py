from .base import TwoChannelSource


def make_source(cfg) -> TwoChannelSource:
    """Factory: returns the configured source (``cfg.source``)."""
    if cfg.source == "simulator":
        from .simulator_source import SimulatorSource
        return SimulatorSource(cfg)
    if cfg.source == "rspduo":
        from .rspduo_source import RSPduoSource
        return RSPduoSource(cfg)
    raise ValueError(f"unknown source '{cfg.source}' (use 'rspduo' or 'simulator')")
