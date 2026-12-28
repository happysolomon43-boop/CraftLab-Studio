"""Colour, lighting, materials and styles: the single owner of how anything looks.

This package is a leaf: it imports only ``studio_core`` and the standard library
(numpy and ``bpy`` lazily, inside the functions that need them). That is what
lets asset builders, the world backend, render workers and the shot renderer all
share it without an import cycle. Functions that touch Blender take the scene or
``bpy`` they act on; nothing imports ``bpy`` at module level.
"""
