# SPDX-License-Identifier: GPL-3.0-or-later
"""Undo, redo, deletion, and file loading while linked, in Blender with its window open.

Run without -b, so that undo and the add-on's timer behave as they do for a user:

    blender --factory-startup --python-exit-code 1 --python tests/test_undo.py

The design comes from a stand-in for transport.poll, so SolidCraft is not needed. Everything else,
including the worker thread, the timer, and Blender's undo, is real.
"""
import importlib.util
import os
from pathlib import Path
import sys
import time
import traceback

try:
    import bpy
except ImportError:  # unittest discovery outside Blender
    import unittest
    raise unittest.SkipTest('run inside Blender with its window open')

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('dutchman_link', ROOT / '__init__.py',
                                               submodule_search_locations=[str(ROOT)])
addon = importlib.util.module_from_spec(spec)
sys.modules['dutchman_link'] = addon
spec.loader.exec_module(addon)
addon.register()

source = {'height': 1}


def fake_poll(port, token, previous, *linked):
    height = source['height']
    revision = str(height)
    if revision == previous:
        return None
    faces = [(0, 2, 1), (0, 1, 3), (1, 2, 3), (2, 0, 3)]
    bodies = [dict(name=name, vertices=[(x, 0, 0), (x + 1, 0, 0), (x, 1, 0), (x, 0, height)],
                   faces=faces, colors=['#2277CCFF'] * 4, hash=f'{name}:{height}')
              for name, x in (('First', 0), ('Second', 3))]
    return dict(revision=revision, name='Undo fixture', bodies=bodies, design='fixture')


addon.transport.poll = fake_poll
# Undo and the import after it must not replace the selection in SolidCraft.
sent = []


def fake_select(*args):
    sent.append(args[2])
    return 'sent'


addon.transport.select = fake_select


def linked():
    return [c for c in bpy.data.collections if c.name.startswith('SolidCraft: ')]


def heights():
    return sorted(max(v.co.z for v in o.data.vertices) for c in linked() for o in c.objects)


def settings():
    return bpy.context.window_manager.windows[0].scene.dutchman_link


def up_to_date():
    return (addon._runtime is not None and len(linked()) == 1
            and heights() == [source['height']] * 2 and settings().status.startswith('Linked'))


def in_window(operator, **kwargs):
    window = bpy.context.window_manager.windows[0]
    area = next(a for a in window.screen.areas if a.type == 'VIEW_3D')
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=window, area=area, region=region):
        assert operator(**kwargs) == {'FINISHED'}


def push(message):
    in_window(bpy.ops.ed.undo_push, message=message)


def start_link():
    settings().token = 'synthetic'
    settings().interval = .1
    assert addon.link(bpy.context.window_manager.windows[0].scene)


def move_cube():
    cube = bpy.data.objects['Cube']
    cube.location.x += 1
    push('move the cube')


def steps():
    """Each yield is a condition to reach before going on."""
    push('before linking')
    start_link()
    yield up_to_date

    # One undo goes back past the import; the link has to import again and keep following.
    move_cube()
    in_window(bpy.ops.ed.undo)
    yield up_to_date
    source['height'] = 2
    yield up_to_date
    in_window(bpy.ops.ed.redo)
    yield up_to_date
    source['height'] = 3
    yield up_to_date

    # Several steps back and forth, with a source edit between pushes.
    move_cube()
    source['height'] = 4
    yield up_to_date
    move_cube()
    for operator in (bpy.ops.ed.undo, bpy.ops.ed.undo, bpy.ops.ed.redo, bpy.ops.ed.undo):
        in_window(operator)
        yield up_to_date
    source['height'] = 5
    yield up_to_date
    assert sent == [], sent
    print('UNDO AND REDO OK', flush=True)

    # Deleting the linked collection ends the link and says why.
    bpy.data.collections.remove(linked()[0])
    yield lambda: addon._runtime is None and 'collection was deleted' in settings().status

    # So does deleting the linked scene.
    first = bpy.context.window_manager.windows[0].scene
    second = bpy.data.scenes.new('Linked scene')
    bpy.context.window_manager.windows[0].scene = second
    start_link()
    yield up_to_date
    bpy.context.window_manager.windows[0].scene = first
    bpy.data.scenes.remove(second)
    yield lambda: addon._runtime is None and 'scene was deleted' in settings().status

    # So does loading another file.
    for collection in linked():
        bpy.data.collections.remove(collection)
    start_link()
    yield up_to_date
    in_window(bpy.ops.wm.read_homefile)
    yield lambda: addon._runtime is None and 'another file' in settings().status


class Driver:
    def __init__(self):
        self.steps = steps()
        self.condition = None
        self.deadline = 0

    def __call__(self):
        try:
            if self.condition is not None and not self.condition():
                if time.monotonic() > self.deadline:
                    raise AssertionError(
                        f'timed out: status={settings().status!r} linked={addon._runtime is not None} '
                        f'heights={heights()} source={source["height"]}')
                return .05
            self.condition = next(self.steps)
            self.deadline = time.monotonic() + 15
            return .3
        except StopIteration:
            print('DUTCHMAN UNDO PASS', flush=True)
            os._exit(0)
        except BaseException:
            traceback.print_exc()
            sys.stderr.flush()
            os._exit(1)


bpy.app.timers.register(Driver(), first_interval=1.0, persistent=True)
