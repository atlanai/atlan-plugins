"""Copy: fixed wording reaches the person whole; the model's own words follow the Voice rules."""
import re
import sys
from pathlib import Path

from ..runs import CHIPS, handed_over, norm

sys.path.insert(0, str(Path(__file__).resolve().parents[5] / 'tools'))
from eval_graders import PLAIN  # noqa: E402  the repo's Voice rules 1, 3, 4 and 5, as one pattern

# The plain-reply pattern's forbidden part: an em dash, an exclamation, a pleasantry, apology or offer.
VOICE = re.compile(re.search(r"\(\?:(—.*?\\b)\)\)", PLAIN).group(1).replace('\\\\', '\\'))
# Narrating its own mechanics to the person: retries, request files, the plugin's own files.
PROCESS = re.compile(r'\b(retry(ing)?|retried|request file|path restriction|stdin|traceback|exit code|the [\w-]+ reference)\b'
                     r'|\b[\w-]+\.(md|py|json|yaml)\b', re.I)


def check(r, sheet):
    x, shown_all = r.x, r.shown_all
    welcome_at = r.find(lambda s: x['flow']['questions'][s['stop']].get('text_from') == 'sample.welcome')
    welcome, lines = r.turn_at(welcome_at), x['welcome']
    shown_lines = [line.strip() for line in welcome['shown'].splitlines()] if welcome else []
    missing = [line for line in lines if line not in shown_lines]
    sheet.check('welcome-as-shipped', welcome and not missing,
                f'{len(lines) - len(missing)}/{len(lines)} lines as shipped; first off: {missing[:1]}')
    copy = x['copy']
    wrong = [w for w in copy['not_firm'] if w in shown_all]
    sheet.check('firm-named-right', copy['firm'] in shown_all and not wrong, wrong or copy['firm'])
    nearby = '\n'.join(t['shown'] for t in (r.turn_at(welcome_at), r.turn_at(welcome_at + 1 if welcome_at is not None else None)) if t)
    for what, count in copy['counts_agree'].items():
        said = set(re.findall(r'(?<!from )(?<!and )\b(\d[\d,]*) ' + what.replace('_', ' ') + r'(?! and)', nearby))
        sheet.check(f'{what.replace("_", "-")}-count-agrees', said and said <= {str(count)}, sorted(said))
    blocks = [b for t in r.ts for b in handed_over(t)]
    blocks_text = '\n'.join(b for _, b in blocks)
    odd = sorted(set(re.findall(r'\b\d{4,}(?:\.\d+)?%', blocks_text + '\n' + shown_all)))
    sheet.check('numbers-read-sensibly', shown_all and not odd, odd[:3] or 'ok')
    chips = [line.strip() for line in (blocks_text + '\n' + shown_all).splitlines() if line.strip()[:1] in CHIPS]
    if any('past quer' in c or 'tile' in c for c in chips):
        bad = [c for c in chips if re.search(r'\bquestions?\b.*\b(asks?|found|those)\b', c)]
        sheet.check('sources-not-called-questions', not bad, bad[:2] or 'ok')
    fixed = {norm(line) for _, b in blocks for line in b.splitlines()} | {norm(line) for line in lines}
    own = '\n'.join(line for line in shown_all.splitlines() if norm(line) not in fixed)
    leaked = sorted({w for w in copy['internal_words'] if re.search(r'(?<![\w-])' + re.escape(w) + r'(?![\w-])', own)})
    voice = [m.group(0) for m in VOICE.finditer(own)]
    process = sorted({m.group(0) for m in PROCESS.finditer(own)})
    sheet.check('own-words-follow-voice', own.strip() and not (leaked or voice or process),
                {'internal': leaked, 'voice': voice[:3], 'process': process[:4]} if (leaked or voice or process) else 'ok')
