"""Standalone night SR for the cab. The desktop mirror is never re-captured."""

import numpy as np
from PySide6.QtGui import QImage, QPainter

from .screen import WIDTH, HEIGHT
from .sr import render_sr


def render_display(data, compact=False):
    """Straight RGBA in display orientation, independent of DPI and window size."""
    rgba = np.empty((HEIGHT, WIDTH, 4), np.uint8)
    canvas = QImage(rgba.data, WIDTH, HEIGHT, WIDTH * 4, QImage.Format_RGBA8888)
    with QPainter(canvas) as p:
        render_sr(p, data, WIDTH, HEIGHT, night=True, compact=compact)
    return rgba
