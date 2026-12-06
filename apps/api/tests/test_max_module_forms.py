from pathlib import Path
from shutil import which
from subprocess import run

import pytest


@pytest.mark.skipif(not which("node"), reason="Node is required for MAX module checks")
def test_form_evaluation_uses_visible_answers_and_server_prices():
    model = (
        Path(__file__).resolve().parents[1]
        / "src/yleum_api/templates/max-modular/v1/modules/forms/src/lib/modular/forms/model.ts"
    )
    script = """
        import assert from 'node:assert/strict';
        import { pathToFileURL } from 'node:url';
        const { cleaningStarter, evaluateForm } = await import(pathToFileURL(process.argv[1]));

        const form = cleaningStarter(true);
        const [area, oven] = form.fields;
        const answers = new FormData();
        answers.set(area.id, '50');
        answers.set(oven.id, 'yes');
        answers.set('quoteMinor', '1');
        const cleaning = evaluateForm(form, answers, true);
        assert.equal(cleaning.quoteMinor, 460000);
        assert.deepEqual(cleaning.quoteLines.map(line => line.totalMinor), [400000, 60000]);
        assert.equal(evaluateForm(form, answers, false).quoteMinor, null);

        const note = {
            id: '60b8b31e-f9aa-46c8-9660-5aaa87eb1746', label: 'Комментарий',
            kind: 'text', options: [], required: true, priceMinor: null,
            showWhen: { fieldId: oven.id, value: 'yes' },
        };
        const withNote = { ...form, fields: [...form.fields, note] };
        assert.ok(evaluateForm(withNote, answers, true).errors[note.id]);
        answers.set(note.id, '  После 10:00  ');
        assert.deepEqual(evaluateForm(withNote, answers, true).answers.at(-1), {
            label: note.label, value: 'После 10:00',
        });
        answers.delete(oven.id);
        answers.set(area.id, '50,25');
        const hidden = evaluateForm(withNote, answers, true);
        assert.equal(hidden.quoteMinor, 402000);
        assert.ok(hidden.answers.every(answer => answer.label !== note.label));
        const fixed = evaluateForm({ ...withNote, basePriceMinor: 12505 }, answers, true);
        assert.equal(fixed.quoteMinor, 414505);
        const tinyUnit = { ...form, fields: [{ ...area, priceMinor: 3 }] };
        const rounded = evaluateForm(tinyUnit, answers, true);
        assert.equal(rounded.quoteMinor, 151);
        answers.append(area.id, '9999');
        assert.ok(evaluateForm(withNote, answers, true).errors[area.id]);
    """
    result = run(
        ["node", "--experimental-strip-types", "--input-type=module", "-e", script, str(model)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr
