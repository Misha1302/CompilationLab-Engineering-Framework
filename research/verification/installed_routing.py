from pathlib import Path
import argparse
import tempfile,subprocess,json,sys
parser = argparse.ArgumentParser(description="Route eight synthetic tasks in an isolated project with linked framework skills")
parser.add_argument("--model", required=True)
args = parser.parse_args()
root=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(root/'scripts'))
from link_skills import install
from library import read
needle={'1':'quality-orchestrator','2':'product-orchestrator','3':'interface-review','4':'contract-review','5':'research-orchestrator','6':'release-orchestrator','7':'security-orchestrator','8':'engineering-orchestrator'}
tasks=['Спроектировать проверку качества тестов с мутантом, негативными вводами и оракулами доставки.',
 'Проверить готовность клиентского сегмента платить и запланировать эксперимент с ценой.',
 'Проверить видимость ошибки и порядок фокуса при клавиатурной навигации узкой формы.',
 'Определить протокол побочных эффектов после тайм-аута и повторного вызова с тем же ключом.',
 'Сопоставить два независимых эксперимента и противоречащие первоисточники.',
 'Проверить допустимость canary с конкретными хешами артефактов и совместимостью миграции.',
 'Проверить отзыв полномочий и защиту данных между арендаторами.',
 'Организовать новое межкомпонентное изменение: настроить исполнителей и интегрировать результат.']
with tempfile.TemporaryDirectory(prefix='framework-discovery-') as t:
 d=Path(t)
 subprocess.run(['git','init','-q',str(d)],check=True)
 install(d,needle.values(),True)
 prompt='В этом тестовом проекте открой SKILL.md для наиболее подходящего навыка по задаче 4, затем выбери по одному из восьми установленных проектных навыков для каждой задачи. Верни только JSON объект, ключ строковый номер, значение точное имя. Имена возьми из доступного каталога.\n'+'\n'.join(f'{i}. {s}' for i,s in enumerate(tasks,1))
 cmd=['codex','exec','--ephemeral','--ignore-user-config','-s','read-only','-m',args.model,'-c','model_reasoning_effort="low"','-C',t,'--json','-o',str(d/'answer'),'-']
 a=subprocess.run(cmd,input=prompt,text=True,capture_output=True,timeout=180)
 raw=(d/'answer').read_text().strip().removeprefix('```json').removesuffix('```').strip() if (d/'answer').exists() else ''
 try: actual=json.loads(raw)
 except ValueError: actual={}
 events=[]
 for l in a.stdout.splitlines():
  try: events.append(json.loads(l))
  except ValueError: pass
 commands=[e.get('item',{}).get('command','') for e in events if e.get('type')=='item.completed' and e.get('item',{}).get('type')=='command_execution']
 result=dict(scope='Installed all eight symlinks in disposable checkout; user asks to select project skills; one explicit read requested. Automatic server-side invocation is outside scope.',version=subprocess.check_output(['codex','--version'],text=True).strip(),model=args.model,exit_code=a.returncode,number_of_observed_commands=len(commands),observed_read_of_contract_skill=any('contract-review' in c and 'SKILL.md' in c for c in commands),requests=tasks,expected=needle,selected=actual,correct=sum(actual.get(k)==v for k,v in needle.items()))
 (root/'research/verification/installed-routing.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
