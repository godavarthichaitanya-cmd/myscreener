import pathlib, re
pat = re.compile(r'[}\)\]]\s*@\w')
for p in pathlib.Path('.').rglob('*.py'):
    if 'venv' in p.parts:
        continue
    for i, line in enumerate(p.read_text(encoding='utf-8').splitlines(), 1):
        if pat.search(line):
            print(p, i, line.strip()[:90])