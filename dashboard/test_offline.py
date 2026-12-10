"""Проверка передачи CSV обработчика в JSON и Markdown."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]

def main():
    with tempfile.TemporaryDirectory() as folder:
        d=Path(folder)
        (d/'daily.csv').write_text('day,platform,attempts,empty,load_errors,parse_errors,availability,mean_length,duplicate_positions\n2026-12-01,control,2,1,1,0,0.5,0,0\n')
        (d/'changes.csv').write_text('day,previous_day,platform,scenario,common,total,jaccard\n2026-12-02,2026-12-01,control,S001,0,0,\n')
        command=['node',str(ROOT/'dashboard/build.ts'),'--workbook',str(ROOT/'outputs/Качество_поиска_—_согласованная_разметка.xlsx'),'--python',sys.executable,'--handler-dir',str(d),'--handler-source','Контрольный пример','--format','json','--output',str(d/'data.json')]
        subprocess.run(command,check=True,capture_output=True)
        data=json.loads((d/'data.json').read_text())
        assert len(data['handler']['daily'])==1 and len(data['handler']['changes'])==1
        subprocess.run([sys.executable,str(ROOT/'dashboard/report.py'),str(d/'data.json'),str(d/'report.md')],check=True)
        report=(d/'report.md').read_text()
        assert 'control' in report and '50.0%' in report and 'Контрольный пример' in report
        assert '| 2026-12-02 | 2026-12-01 | control | S001 | 0 | 0 | — |' in report
        assert 'Нормализованный архив наблюдений для расчёта не передан.' not in report
        assert '<html' not in (d/'data.json').read_text()
    print('CSV → JSON → Markdown проверены.')

if __name__=='__main__': main()
