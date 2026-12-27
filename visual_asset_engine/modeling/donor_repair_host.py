"""Host side of donor repair: verify inputs, run Blender, publish atomically."""
import os
import tempfile
from pathlib import Path

from blender_runtime import run_native
from reference_engine.common import ROOT, digest, read, write
from visual_asset_engine import external_library
from visual_asset_engine.construction.contracts import require
from visual_asset_engine.modeling.donor_repair_blender import RESULT_SCHEMA, validate_recipe
from visual_asset_engine.modeling.native_host import command


def repair_donor(asset, recipe_path, output):
    donor, record = external_library.verify_donor(asset)
    recipe = validate_recipe(read(Path(recipe_path).resolve(strict=True)))
    require(recipe['donor_sha256'] == record['sha256'], 'Recipe was written for a different donor file')
    destination = Path(output).resolve()
    receipt_path = destination.with_suffix('.receipt.json')
    require(destination.suffix == '.blend' and not destination.exists() and not receipt_path.exists(),
            'Choose a new .blend output')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='.donor-repair-', dir=destination.parent) as temp:
        stage = Path(temp)
        candidate, request, metrics_path = stage / 'candidate.blend', stage / 'request.json', stage / 'metrics.json'
        write(request, {'donor': str(donor), 'recipe': recipe, 'output': str(candidate)})
        arguments = command()
        arguments.insert(1, '--background')
        run_native(arguments + ['--python-exit-code', '1', '--python',
                                str(ROOT / 'blender/studio_donor_repair_worker.py'), '--',
                                str(request), str(metrics_path)], check=True, timeout=900)
        metrics = read(metrics_path)
        require(digest(donor) == record['sha256'], 'Donor changed during repair')
        report = {'schema': RESULT_SCHEMA, 'asset': asset, 'donor_sha256': record['sha256'],
                  'output_sha256': digest(candidate), **metrics,
                  **{k: record[k] for k in ('license', 'author', 'source')},
                  'status': 'repair_candidate', 'requires_review': True}
        side = stage / 'receipt.json'
        write(side, report)
        os.link(candidate, destination)
        try:
            os.link(side, receipt_path)
        except BaseException:
            destination.unlink(missing_ok=True)
            raise
    return {**report, 'output': str(destination), 'receipt': str(receipt_path)}
