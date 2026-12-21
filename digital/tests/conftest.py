import os
from pathlib import Path
import pytest
@pytest.fixture
def out(request,tmp_path):
    # M6 runs every test again in isolation, preventing repeated writes to evidence.
    root=Path(os.environ.get('DIGITAL_OUTPUT',tmp_path))
    folder=root/request.module.__name__.split('_')[-1]
    folder.mkdir(parents=True,exist_ok=True)
    return folder
