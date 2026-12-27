"""Host side of `base-fit`: hash-gate the approved base, run managed Blender, publish atomically."""
import os
import tempfile
from pathlib import Path

from blender_runtime import run_native
from reference_engine.common import ROOT, digest, read, write
from visual_asset_engine.construction.contracts import require
from visual_asset_engine.modeling.native_host import command

from . import base_fit


def fit_base(base_blend, spec_path, output, timeout=900):
    """Derive `output` (.blend) and `<output>.fit.json`; the approved base is never written."""
    spec = base_fit.validate_spec(read(Path(spec_path).resolve(strict=True)))
    approved = base_fit.APPROVED_BASES[spec['base_id']]
    source = Path(base_blend).resolve(strict=True)
    require(source.is_file() and digest(source) == approved['sha256'],
            f"Not the approved base {spec['base_id']}: expected {approved['file']} with the recorded SHA-256")
    destination = Path(output).resolve()
    receipt = destination.with_name(destination.name + '.fit.json')
    require(destination.suffix == '.blend' and not destination.exists() and not receipt.exists(),
            'Choose a new .blend output')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.basefit-', dir=destination.parent) as temp:
        stage = Path(temp)
        candidate, request, result = stage / 'candidate.blend', stage / 'request.json', stage / 'result.json'
        write(request, {'spec': spec, 'blend': str(source), 'output': str(candidate)})
        arguments = command()
        arguments.insert(1, '--background')
        run_native(arguments + ['--python-exit-code', '1', '--python', str(ROOT / 'blender/studio_base_fit_worker.py'),
                                '--', str(request), str(result)], check=True, timeout=timeout)
        report = read(result)
        require(digest(source) == approved['sha256'], 'The approved base changed during the fit')
        require(report['verification']['passed'],
                'Fit rejected: ' + '; '.join(report['verification']['failures']))
        report.update(base_id=spec['base_id'], base_sha256=approved['sha256'], spec=spec,
                      output=str(destination), output_sha256=digest(candidate))
        write(stage / 'receipt.json', report)
        os.link(candidate, destination)
        os.link(stage / 'receipt.json', receipt)
    return report
