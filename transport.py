# SPDX-License-Identifier: GPL-3.0-or-later
"""Blender adapter using the vendored Dutchman Bridge control client."""
import hashlib
import io
import json

try:
    from .dutchman_link.vendor import solidcraft_bridge as bridge
    from .mesh import read_3mf
except ImportError:
    # Direct loading is useful for the standalone standard-library tests.
    import importlib.util
    from pathlib import Path
    import sys
    root = Path(__file__).resolve().parent
    package_name = 'dutchman_link'
    if package_name not in sys.modules:
        spec = importlib.util.spec_from_file_location(package_name, root / 'dutchman_link/__init__.py',
                                                      submodule_search_locations=[str(root / 'dutchman_link')])
        package = importlib.util.module_from_spec(spec)
        sys.modules[package_name] = package
        spec.loader.exec_module(package)
    from dutchman_link.vendor import solidcraft_bridge as bridge
    spec = importlib.util.spec_from_file_location('_dutchman_mesh', root / 'mesh.py')
    mesh = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mesh)
    read_3mf = mesh.read_3mf

ControlError = bridge.Error
token_path = bridge.token_path


class Client(bridge.Session):
    """Compatibility spelling for existing Blender-side calls."""


def signature(info):
    """Legacy helper retained for callers; polling uses exported content."""
    if 'revision' not in info:
        return None
    return json.dumps({k: info.get(k) for k in
                       ('name', 'path', 'revision', 'bodies', 'components', 'occurrences')}, sort_keys=True)


def export_snapshot(client):
    """Decode Bridge's named 3MF geometry into Blender mesh records."""
    geometry = client.export('3mf')
    return read_3mf(io.BytesIO(geometry.data))


def design_id(client, info):
    """Which design SolidCraft's commands act on now.

    An older SolidCraft has no document.revision; its file, or name, stands in.
    """
    try:
        return client.execute('document.revision')['document_id']
    except bridge.CommandError as exc:
        if not str(exc).startswith('unknown command'):
            raise
        return 'path:' + str(info.get('path') or info.get('name'))


def select(port, token, names, design):
    """Select the named bodies of the linked design in SolidCraft.

    Returns 'sent', or why nothing was sent: 'other' while another design is active, 'sketch'
    while a sketch is open. Neither the other design nor the sketch is touched.
    """
    with Client(port, token) as client:
        info = client.call('document.inspect', {'measure': False})
        if design_id(client, info) != design:
            return 'other'
        if info.get('active_sketch') is not None:
            return 'sketch'
        if names:
            client.execute('select.set', {'items': [{'type': 'body', 'name': n} for n in names]})
        else:
            client.execute('select.clear')
    return 'sent'


def poll(port, token, previous, linked=None):
    """Fetch once on Link's worker, suppressing identical decoded content.

    With `linked`, the id of the design already imported, another active design is not exported:
    the reply is {'other': its name}.
    """
    with Client(port, token) as client:
        info = client.call('document.inspect', {'measure': False})
        design = design_id(client, info)
        if linked is not None and design != linked:
            return {'other': info.get('name', '')}
        bodies = export_snapshot(client)
        after = client.call('document.inspect', {'measure': False})
        fields = lambda value: {k: value.get(k) for k in ('name', 'path', 'bodies', 'parameters')}
        if fields(after) != fields(info) or design_id(client, after) != design:
            raise ControlError('Design changed during export; retrying next poll')
        content = dict(metadata=fields(after), bodies=[(b['name'], b['hash']) for b in bodies])
        revision = hashlib.sha256(json.dumps(content, sort_keys=True).encode()).hexdigest()
        if revision == previous:
            return None
        return dict(revision=revision, design=design, name=after.get('name', 'Design'), bodies=bodies)
