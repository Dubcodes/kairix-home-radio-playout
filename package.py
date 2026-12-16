"""Build a source-only development ZIP from an explicit public file allowlist."""
from pathlib import Path
import zipfile


ROOT = Path(__file__).resolve().parent
NAME = 'kairix-home-radio-playout-v0.2.0-dev'
FILES = (
    'README.md', 'CHANGELOG.md', 'DEPENDENCIES.md', 'requirements.txt',
    'config.example.json', 'Settings.html', 'setup.bat', 'start.bat',
    'check.bat', 'simulate.bat', 'radio.py', 'coordinator.py',
    'configuration.py', 'operational.py', 'persistence.py', 'playout.py',
    'rotation.py', 'library.py', 'audio_analysis.py', 'analysis_service.py',
    'audio_gain.py', 'playback_history.py', 'build_settings.py',
    'native_audio_probe.py', 'package.py', 'SECURITY.md',
    'docs/DEVELOPMENT.md', 'docs/MIGRATION.md', 'docs/OPERATIONAL_SETTINGS.md',
    'examples/home-assistant/README.md',
    'examples/home-assistant/radio-dashboard.yaml',
    'examples/home-assistant/viewer_automation.yaml',
    'examples/home-assistant/operational-profiles.yaml',
)


def build(destination=None):
    destination = Path(destination or ROOT/'dist'/f'{NAME}.zip')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(destination, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
        for relative in FILES:
            source = ROOT/relative
            if not source.is_file(): raise FileNotFoundError(source)
            archive.write(source, f'{NAME}/{relative}')
    return destination


if __name__ == '__main__':
    print(build())
