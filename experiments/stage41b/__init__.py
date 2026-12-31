"""Separate queue validity from speculative payload writes in ordinary Xumi."""
from pathlib import Path

from ..stage41a import dispatch

HERE = Path(__file__).resolve().parent


def caller(work, lag):
    return dispatch(work, lag, HERE/"Dispatch.xum")
