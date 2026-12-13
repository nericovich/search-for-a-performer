"""Rebuild the fixed 13 December demo from the workbook and sanitized attempt log."""
import argparse
import csv
import json
import os
from collections import Counter
from pathlib import Path
from reportlab.pdfgen.canvas import Canvas
from reportlab.lib.colors import HexColor
from reportlab.pdfbase import pdfmetrics as fm
from reportlab.pdfbase.ttfonts import TTFont
from agreed_report import analyze
from api_report import BOOK, ROOT
from part4_report import bounds

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('output', type=Path, nargs='?', default=Path('search-quality-demo.pdf'))
args = parser.parse_args()
fonts = [
    (Path(os.environ.get('PDF_FONT_DIR', '/System/Library/Fonts/Supplemental')), 'Arial.ttf', 'Arial Bold.ttf'),
    (Path('C:/Windows/Fonts'), 'arial.ttf', 'arialbd.ttf'),
    (Path('/usr/share/fonts/truetype/liberation2'), 'LiberationSans-Regular.ttf', 'LiberationSans-Bold.ttf'),
]
for folder, regular, bold in fonts:
    if (folder / regular).is_file() and (folder / bold).is_file():
        fm.registerFont(TTFont('A', str(folder / regular)))
        fm.registerFont(TTFont('B', str(folder / bold)))
        break
else:
    parser.error('Укажите PDF_FONT_DIR с файлами Arial.ttf и Arial Bold.ttf или установите Liberation Sans.')

rows,scenarios,_,final,_=analyze(BOOK)
with (ROOT / 'outputs/search-positions-2026-12-13.csv').open(encoding='utf-8-sig') as source:
    table = list(csv.DictReader(source))
for item in table:
    for key in ('first', 'last', 'visible', 'filled', 'unknown', 'promoted', 'graded'):
        item[key] = int(item[key]) if item[key] else None
audit = json.loads((ROOT / 'outputs/search-audit.json').read_text(encoding='utf-8'))
sites=['Яндекс Исполнители','Профи.ру','Авито Услуги']
first=[r for r in table if r['first']]
last=[r for r in table if r['last']]
assert len(last)==len(first)==288 and len(table)==297
av=[r for r in table if r['platform']==sites[2] and r['status']=='ok']
assert len(av)==98 and sum(i['promoted'] for i in av)==478
assert sum(r['filled'] for r in av if r['promoted'])==1
assert sum(r['visible'] for r in last)==1440 and sum(r['filled'] for r in last)==971
assert sum(r['unknown'] for r in last)==469 and sum(r['filled']==5 for r in last)==194
assert sum(r['visible'] for r in first)==1415 and sum(r['status']=='empty' for r in first)==5
assert sum(r['status']=='empty' for r in last)==0
assert not any(r['graded'] for r in table)
assert {r['scenario']:r['filled'] for r in last if r['platform']==sites[2] and r['filled']} == {
    'S031':1, 'S054':5, 'S060':5
}
assert sum(bool(r['promoted']) for r in av)==96
assert audit['profi']==dict(cards=485, names=484, descriptions=466, missing_about=18, unresolved=1)
assert audit['retries'][sites[0]+' S025']==dict(common=2, total=8, jaccard=0.25)
assert audit['retries'][sites[1]+' S063']==dict(common=5, total=5, jaccard=1.0)
for site, count in zip(sites[:2], [44, 27]):
    assert audit['providers'][site]==dict(unique=count, repeated=0)
totals = Counter(dict(zip(sites, [155, 160, 160])))
for attempt in table:
    totals[attempt['platform']] += attempt['visible']
assert [totals[s] for s in sites] == [640, 645, 650]
present = dict(zip(sites,[622,645,635]))
def pct(n,d):
 return f'{100*n/d:.1f}'.replace('.0','').replace('.',',')+'%'
out = str(args.output)
W,H=640,820
c=Canvas(out,pagesize=(W,H))
c.setTitle('Качество поиска мастеров в Санкт-Петербурге')
c.setAuthor('Команда исследования качества поиска')
ink='#142F3A'; muted='#445C68'; teal='#006B5E'; green='#007C68';yellow='#F0B342';gray='#DBE5EB';pale='#E9F5F1'
def box(x,y,w,h,col,rad=0):
 c.setFillColor(HexColor(col));c.roundRect(x,H-y-h,w,h,rad,fill=1,stroke=0)
def text(x,y,s,size=13,font='A',col=ink,align='left',maxwidth=None):
 w=fm.stringWidth(s,font,size)
 if maxwidth: assert w<maxwidth,(s,w,maxwidth)
 assert x+w*(align=='left')<620,(s,w)
 c.setFont(font,size);c.setFillColor(HexColor(col))
 {'left':c.drawString,'right':c.drawRightString,'center':c.drawCentredString}[align](x,H-y,s)
def head(i,title,source):
 box(0,0,W,7,teal)
 text(34,40,'САНКТ-ПЕТЕРБУРГ    /    РЕМОНТ СТИРАЛЬНЫХ МАШИН',11,'B',teal)
 text(606,40,'Демо   •   13.12.2026   /   Версия 3',11,'A',muted,'right')
 text(34,88,title,30,'B')
 box(34,767,572,1,gray)
 text(34,791,source,10,'A',muted)
 text(606,791,str(i)+' / 4',11,'B',teal,'right')
def kpis(items):
 for i,(n,title) in enumerate(items):
  x=34+i*194
  box(x,160,184,80,teal if not i else '#F0F5F5',9)
  text(x+13,196,n,26,'B',ink if i else '#FFFFFF')
  text(x+13,221,title,12,'A',muted if i else '#FFFFFF',maxwidth=162)
def note(y,header,lines):
 box(34,y,572,39+len(lines)*18,pale,9)
 text(48,y+24,header,14,'B',teal)
 for j,line in enumerate(lines):text(48,y+46+j*18,line,12.5,maxwidth=545)
head(1,'Качество поиска мастеров','Источник — согласованная разметка S019, первый срез от 26.11.2026.')
text(34,118,'«Замена сливного насоса стиральной машины на дому»',17,'B',teal)
text(34,140,'S019   /   Один запрос, три площадки, по пять сохранённых карточек',13,'A',muted)
kpis([('9 из 15','точных ответов'),('3 из 3','площадок дали ответ'),('2 из 15','неопределённых оценок')])
text(34,279,'У каждой площадки по три точных ответа',19,'B')
text(34,307,'Площадка',12,'B',muted)
text(330,307,'Позиция карточки',12,'B',muted,'center')
text(604,307,'Доля точных',12,'B',muted,'right')
for j,site in enumerate(sites):
 a=sorted((r['Позиция'],bounds(final[r['ID строки']])) for r in rows if r['ID строки'].startswith('S019-1-') and r['Площадка']==site)
 lo=sum(x[0] for _,x in a)*20;hi=sum(x[1] for _,x in a)*20
 assert lo==60 and hi==[80,60,80][j]
 y=320+j*46
 text(34,y+23,site,13,'B')
 for i,(pos,(l,h)) in enumerate(a):
  x=201+i*53
  box(x,y,47,35,green if l else yellow if h else gray,5)
  text(x+23.5,y+23,str(pos),14,'B','#FFFFFF' if l else ink,'center')
 text(604,y+24,(f'{lo}–{hi}%' if hi>lo else f'{lo}%'),17,'B',teal,'right')
for x,color,name in [(34,green,'Точное совпадение'),(212,gray,'Частичное'),(365,yellow,'Недостаточно данных')]:
 box(x,470,11,11,color,2);text(x+17,480,name,12)
text(34,510,'Точный ответ подтверждает и замену насоса, и выезд на дом. Нижняя граница',13)
text(34,529,'учитывает такие ответы. Верхняя добавляет возможные совпадения с оценкой unknown.',13)
note(554,'Почему у Яндекса на четвёртой позиции стоит «неизвестно»',[
'В каталоге есть замена насоса, но выезд указан для электромонтажа. Предлагаем',
'выше показывать мастеров, которые подтвердили выезд по запрошенной услуге.',
'В эксперименте сравним точность первых пяти позиций и долю пустых выдач.'])
text(34,687,'Ограничения сравнения',15,'B')
for i,s in enumerate(['Порядок карточек после исключения рекламы не подтверждён. В ссылках Профи.ру',
'нет слов «на дому». Сопоставимость массового сбора разобрана на стр. 2.']):text(34,711+i*19,s,13,'A',muted)
c.showPage()
head(2,'Где подтверждён порядок выдачи','Источники — журнал API, 98 страниц Авито и правила определения органического порядка команды.')
text(34,118,'Последняя попытка по каждой паре «сценарий × площадка»',16,'B',teal)
text(34,140,'Для 96 запросов на каждой площадке сохранено по пять видимых карточек.',13,'A',muted)
kpis([('194 из 288','полных топ-5'),('971 из 1 440','подтверждено мест'),('469','мест с неясным рангом')])
text(34,274,'Сколько органических мест можно учитывать',18,'B')
text(34,305,'Площадка',12,'B',muted)
text(438,305,'Мест из 480',12,'B',muted,'right')
text(603,305,'Полных топ-5 из 96',12,'B',muted,'right')
for j,site in enumerate(sites):
 group=[r for r in last if r['platform']==site]
 n=sum(r['filled'] for r in group)
 full=sum(r['filled']==5 for r in group)
 y=332+35*j
 text(34,y,site,13,'B')
 box(196,y-11,181,12,gray)
 box(196,y-11,181*n/480,12,green)
 text(438,y,str(n),14,'B',teal,'right')
 text(603,y,str(full),14,'B',ink,'right')
text(34,432,'У Авито полностью подтверждены S054 и S060. В S031 подтверждено только первое',13)
text(34,450,'место. В остальных 93 выдачах порядок не установлен. Карточки в них есть.',13)
box(34,472,572,144,'#FFF4DB',9)
text(48,497,'Авито   /   Все успешные попытки, включая повторы',15,'B')
text(48,541,pct(sum(r['promoted'] for r in av),490),27,'B','#874600')
text(48,565,'478 из 490 позиций',11,'B','#874600')
for i,s in enumerate([
 'В 96 из 98 выдач есть пометка «Продвинуто». Она оставляет',
 'рекламный статус неизвестным. С первой такой позиции',
 'органический порядок не подтверждён.',
 'В этих 96 выдачах подтверждено одно место. Ещё две',
 'выдачи без пометки дают по пять мест. Всего — 11.']):
 text(200,522+i*18,s,12.5,maxwidth=395)
text(34,650,'Почему общая точность пока не рассчитана',16,'B')
for i,s in enumerate([
 'В исходном журнале Авито все 490 показов отмечены как нерекламные. Для расчёта',
 'мы сверили их с HTML выдач. Для Яндекса и Профи.ру использовали журнал API.',
 'В API нет опубликованных оценок релевантности новых карточек. Для сравнения',
 'площадок нужны оценки на общих запросах и сопоставимые органические позиции.']):
 text(34,676+19*i,s,13,'A',muted)
c.showPage()
head(3,'Что изменили повторные попытки','Источники — журнал API по S025–S120 и правила сопоставления ID из ветки integration.')
text(34,118,'Массовый сбор   /   11–12 декабря 2026 года',17,'B',teal)
text(34,140,'96 сценариев на трёх площадках. Обе даты относятся к одному сбору.',13,'A',muted)
kpis([('288','пар «запрос × площадка»'),('297','попыток сбора'),('1 460','сохранённых карточек')])
text(34,277,'После повторных попыток пустых выдач не осталось',18,'B')
text(34,302,'Один столбец — один сценарий. Слева направо идут S025–S120.',13,'A',muted)
for i,s in enumerate(sites):
 g=sorted([r for r in first if r['platform']==s],key=lambda r:r['scenario'])
 y=321+i*52
 text(34,y+14,s,12.5,'B')
 n=sum(r['status']=='empty' for r in g)
 text(605,y+14,str(n)+' из 96 пустых',12,'B',ink,'right')
 for k,r in enumerate(g):
  box(34+k*5.96,y+23,4.7,13,green if r['visible']==5 else yellow,1)
for x,col,t in [(34,green,'Пять видимых карточек'),(212,yellow,'Пустая выдача при первой попытке')]:
 box(x,486,11,11,col,2);text(x+17,496,t,12)
for i,line in enumerate([['Попытка','По 5 карточек','Пустые','Позиций','Доля пустых'],['Первая','283','5','1 415','1,74%'],['Последняя','288','0','1 440','0%']]):
 y=519+34*i
 box(34,y,572,33,'#EEF4F4' if not i else '#F8FAFA')
 for j,(x,s) in enumerate(zip([44,245,342,455,594],line)):
  text(x,y+21,s,12,'B' if not i or not j else 'A',ink,'right' if j else 'left')
note(636,'Как меняется состав за несколько минут',[
'В двух запусках S025 на Яндексе совпали 2 из 8 уникальных мастеров. Индекс',
'Жаккара равен 0,25. У Профи.ру в S063 совпали все 5 мастеров, индекс равен 1.',
'Между попытками прошло около 15 и 3 минут соответственно. Для вывода',
'о динамике по дням нужны отдельные сборы на тех же сценариях.'])
c.showPage()
head(4,'Проверка данных по площадкам','Источники — API проекта и HTML анкет. Наличие ID в полях нормализатора — по сверке команды.')
text(34,118,'Архив и массовый сбор   /   S001–S120',17,'B',teal)
text(34,140,'В архиве 475 карточек, в новом сборе — 1 460 с учётом повторных попыток.',13,'A',muted)
kpis([('120','сценариев'),('403','попытки поиска'),('1 935','сохранённых карточек')])
text(34,276,'ID исполнителя есть у 98,3% карточек',19,'B')
text(34,303,'Площадка',12,'B',muted)
text(310,303,'С ID / всего',12,'B',muted,'right')
text(406,303,'Без ID',12,'B',muted,'right')
text(603,303,'Доля с ID',12,'B',muted,'right')
for i,(site,key) in enumerate(zip([sites[1],sites[0],sites[2]],['profile_id','seoid в каталоге услуг','seller_id'])):
 y=327+i*54
 n,d=present[site],totals[site]
 text(34,y,site,13,'B')
 text(34,y+17,key,11,'A',muted)
 text(310,y+7,f'{n} / {d}',14,'A',ink,'right')
 text(406,y+7,str(d-n),14,'A',ink,'right')
 box(426,y-3,106,10,gray)
 box(426,y-3,106*n/d,10,green)
 text(603,y+7,pct(n,d),14,'B',teal,'right')
 box(34,y+27,572,1,gray)
box(34,471,572,43,pale,6)
text(45,498,'Все площадки',14,'B',teal)
text(310,498,'1 902 / 1 935',14,'B',ink,'right')
text(406,498,str(sum(totals.values())-sum(present.values())),14,'B',ink,'right')
text(603,498,pct(sum(present.values()),sum(totals.values())),16,'B',teal,'right')
text(34,537,'У Авито ID объявления есть у всех 650 карточек. Для сопоставления мастеров нужен',13)
text(34,556,'ID продавца. Карточки без ID нельзя автоматически считать новыми исполнителями.',13)
text(34,585,'В 96 последних пятёрках на каждой площадке по ID из ссылок найдено 44 разных',13)
text(34,604,'мастера на Яндексе и 27 на Профи.ру. Внутри каждой пятёрки повторов нет.',13)
note(628,'Профи.ру   /   Проверка 485 новых карточек по HTML',[
'Имя подтвердилось у 484 карточек (99,8%), описание — у 466 (96,1%).',
'В 18 анкетах отсутствует раздел «О себе». Ещё одну анкету не удалось',
'однозначно связать с ID профиля. Эти поля остаются пустыми.',
'По отчёту команды обновлены 97 выдач Профи.ру и 96 выдач Авито.'])
c.showPage();c.save()
