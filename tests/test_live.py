# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in live test: a real SolidCraft and a real Blender, both on throwaway profiles.

    DUTCHMAN_LIVE=1 python3 -m unittest discover -s tests -p test_live.py -v

Linux only. SOLIDCRAFT and BLENDER name the programs; otherwise they are found on PATH, and
Blender also as the Flathub app. SolidCraft opens a window: DUTCHMAN_LIVE_DISPLAY names the X
display to use; otherwise an Xvfb is started, and without one the test is skipped. DUTCHMAN_SHOTS keeps the
before and after renders. The test is skipped unless opted in and both programs are present.
It never uses the desktop's own display unless DUTCHMAN_LIVE_DISPLAY names it.
"""
import os
from pathlib import Path
import select
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
FLATPAK_ID = 'org.blender.Blender'


def solidcraft_command():
    if os.environ.get('SOLIDCRAFT'):
        return shlex.split(os.environ['SOLIDCRAFT'])
    found = shutil.which('solidcraft')
    return [found] if found else None


def blender_command(work, env):
    """The command that starts Blender with `env` added, or None when there is no Blender."""
    named = os.environ.get('BLENDER') or shutil.which('blender')
    if named:
        return shlex.split(named)
    if not shutil.which('flatpak') or subprocess.run(
            ['flatpak', 'info', FLATPAK_ID], capture_output=True).returncode:
        return None
    return (['flatpak', 'run', f'--filesystem={work}', f'--filesystem={ROOT}:ro']
            + [f'--env={k}={v}' for k, v in env.items()] + [FLATPAK_ID])


def stop(process):
    process.terminate()
    try:
        process.wait(15)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait()


def read_line(descriptor, timeout):
    """The first line from a pipe, or '' when none arrives in time."""
    data, deadline = b'', time.monotonic() + timeout
    while b'\n' not in data:
        left = deadline - time.monotonic()
        if left <= 0 or not select.select([descriptor], [], [], left)[0]:
            return ''
        chunk = os.read(descriptor, 64)
        if not chunk:
            return ''
        data += chunk
    return data.split(b'\n')[0].decode().strip()


class LiveTest(unittest.TestCase):
    def setUp(self):
        if os.environ.get('DUTCHMAN_LIVE') != '1':
            self.skipTest('set DUTCHMAN_LIVE=1 to run against SolidCraft and Blender')
        if not sys.platform.startswith('linux'):
            self.skipTest('the live test runner supports Linux only')
        self.solidcraft = solidcraft_command()
        if not self.solidcraft:
            self.skipTest('SolidCraft not found')
        # Not /tmp: a Flatpak Blender has a private one.
        cache = Path.home() / '.cache'
        cache.mkdir(exist_ok=True)
        self.work = Path(tempfile.mkdtemp(prefix='dutchman-live-', dir=cache))
        self.addCleanup(shutil.rmtree, self.work, ignore_errors=True)
        shots = Path(os.environ.get('DUTCHMAN_SHOTS', self.work / 'shots')).resolve()
        shots.mkdir(parents=True, exist_ok=True)
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        self.env = dict(DUTCHMAN_TEST_PORT=str(self.port), DUTCHMAN_SHOTS=str(shots),
                        SOLIDCRAFT_CONTROL_DIR=str(self.work / 'data/solidcraft/control'),
                        BLENDER_USER_RESOURCES=str(self.work / 'blender'))
        self.blender = blender_command(self.work, self.env)
        if not self.blender:
            self.skipTest('Blender not found')
        if self.blender[0] == 'flatpak' and self.work not in shots.parents:
            self.blender.insert(2, f'--filesystem={shots}')
        self.shots = shots

    def display(self):
        """A display of our own, or the one named for the test. Never just DISPLAY."""
        if os.environ.get('DUTCHMAN_LIVE_DISPLAY'):
            return os.environ['DUTCHMAN_LIVE_DISPLAY']
        if shutil.which('Xvfb'):
            read, write = os.pipe()
            self.addCleanup(os.close, read)
            server = subprocess.Popen(['Xvfb', '-displayfd', str(write), '-screen', '0', '1600x1000x24',
                                       '-nolisten', 'tcp'], pass_fds=[write],
                                      stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            os.close(write)
            self.addCleanup(stop, server)
            number = read_line(read, 30)
            if number:
                return ':' + number
        self.skipTest('no private X display: install Xvfb or set DUTCHMAN_LIVE_DISPLAY')

    def start_solidcraft(self, display):
        env = dict(os.environ, DISPLAY=display, WAYLAND_DISPLAY='', HOME=str(self.work / 'home'),
                   XDG_DATA_HOME=str(self.work / 'data'), XDG_CONFIG_HOME=str(self.work / 'config'),
                   XDG_CACHE_HOME=str(self.work / 'cache'))
        env.pop('SOLIDCRAFT_CONTROL_DIR', None)
        env.pop('SOLIDCRAFT_CONTROL_TOKEN', None)
        (self.work / 'home').mkdir()
        log = (self.work / 'solidcraft.log').open('w')
        self.addCleanup(log.close)
        process = subprocess.Popen(self.solidcraft + ['--new-instance', '--sample', '--control', str(self.port)],
                                   env=env, stdout=log, stderr=subprocess.STDOUT)
        self.addCleanup(stop, process)
        token = Path(self.env['SOLIDCRAFT_CONTROL_DIR']) / f'{self.port}.token'
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline and process.poll() is None:
            if token.is_file():
                with socket.socket() as probe:
                    if probe.connect_ex(('127.0.0.1', self.port)) == 0:
                        return
            time.sleep(.5)
        self.fail('SolidCraft did not open its control channel:\n'
                  + (self.work / 'solidcraft.log').read_text()[-3000:])

    def run_in_blender(self, script, marker, display=None):
        """Run a test script in Blender: in the background, or with its window on `display`."""
        command, env = list(self.blender), dict(os.environ, **self.env)
        if display is None:
            command.append('-b')
        else:
            env.update(DISPLAY=display, WAYLAND_DISPLAY='')
            if command[0] == 'flatpak':
                at = command.index(FLATPAK_ID)
                command[at:at] = ['--nosocket=wayland', '--socket=x11', f'--env=DISPLAY={display}']
        command += ['--factory-startup', '--python-exit-code', '1', '--python', str(ROOT / 'tests' / script)]
        result = subprocess.run(command, env=env, cwd=self.work, capture_output=True, text=True,
                                timeout=900)
        output = result.stdout + result.stderr
        self.assertEqual(result.returncode, 0, output[-5000:])
        self.assertIn(marker, output, output[-5000:])

    def test_in_blender_and_live_link(self):
        self.run_in_blender('test_reconcile.py', 'DUTCHMAN RECONCILIATION PASS')
        self.run_in_blender('test_sync.py', 'DUTCHMAN SYNC PASS')
        display = self.display()
        self.run_in_blender('test_undo.py', 'DUTCHMAN UNDO PASS', display)
        self.start_solidcraft(display)
        self.run_in_blender('test_link.py', 'DUTCHMAN LINK PASS')
        for name in ('before.png', 'after.png'):
            self.assertGreater((self.shots / name).stat().st_size, 1000, name)


if __name__ == '__main__':
    unittest.main()
