"""Local, declarative XDL projects and their public build entry points."""

from .manifest import Project, ProjectError, resolve

__all__ = ["Project", "ProjectError", "resolve"]
