"""Stand-in for torch in LPA tests (see ../README.md): tensors are numpy arrays."""

import numpy as np


def from_numpy(a):
    return np.asarray(a)
