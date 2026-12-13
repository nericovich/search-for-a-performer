"""Rebuild the fixed 13 December demo from the workbook and sanitized attempt log."""
import argparse
import csv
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
with (ROOT / 'outputs/search-collections.csv').open(encoding='utf-8-sig') as source:
    runs = list(csv.DictReader(source))
first=[r for r in runs if int(r['is_first'])]
last=[r for r in runs if int(r['is_last'])]
sites=['Яндекс Исполнители','Профи.ру','Авито Услуги']
assert len(first)==len(last)==288 and len(runs)==297 and sum(int(r['saved']) for r in runs)==1460
assert all(r['filled']=='5' for r in last) and sum(int(r['filled']) for r in first)==1415
# Counts of saved archive cards in the API snapshot of 13 December (S001–S024).
totals = Counter(dict(zip(sites, [155, 160, 160])))
for attempt in runs:
    totals[attempt['platform']] += int(attempt['saved'])
av = [r for r in runs if r['platform'] == sites[2] and r['status'] == 'ok']
assert [totals[s] for s in sites] == [640, 645, 650]
assert len(av) == 98 and sum(int(r['filled']) for r in av) == 490
assert {(r['scenario'], r['platform']) for r in first if r['status']=='empty'} == {
    ('S038',sites[2]), ('S059',sites[1]), ('S060',sites[1]), ('S104',sites[1]), ('S107',sites[1])
}
assert sum(int(r['saved']) for r in runs if r['platform']==sites[1])==485
# Visible labels and identifier coverage come from the team's normalization audit.
promoted,marked=478,96
present=dict(zip(sites,[622,645,635]))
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
 assert x+w*(align=='left')<636,(s,w)
 c.setFont(font,size);c.setFillColor(HexColor(col))
 {'left':c.drawString,'right':c.drawRightString,'center':c.drawCentredString}[align](x,H-y,s)
def head(i,title,source):
 box(0,0,W,7,teal)
 text(34,40,'САНКТ-ПЕТЕРБУРГ    /    РЕМОНТ СТИРАЛЬНЫХ МАШИН',11,'B',teal)
 text(606,40,'Демо   •   13.12.2026   /   Версия 2',11,'A',muted,'right')
 text(34,88,title,30,'B')
 box(34,767,572,1,gray)
 text(34,791,source,10,'A',muted)
 text(606,791,str(i)+' / 3',11,'B',teal,'right')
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
text(604,307,'Точность',12,'B',muted,'right')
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
'нет слов «на дому». По одному запросу нельзя определить лучшую площадку.']):text(34,711+i*19,s,13,'A',muted)
c.showPage()
head(2,'Что изменили повторные попытки','Источники — журнал API по S025–S120 и сверка команды с исходными страницами Авито.')
text(34,118,'Массовый сбор   /   11–12 декабря 2026 года',17,'B',teal)
text(34,140,'96 сценариев на трёх площадках. Обе даты относятся к одному сбору.',13,'A',muted)
kpis([('288','пар «запрос × площадка»'),('297','попыток сбора'),('1 460','карточек с повторами')])
text(34,277,'После повторных попыток пустых выдач не осталось',18,'B')
text(34,302,'Один столбец — один сценарий. Слева направо идут S025–S120.',13,'A',muted)
for i,s in enumerate(sites):
 g=sorted([r for r in first if r['platform']==s],key=lambda r:r['scenario'])
 y=321+i*52
 text(34,y+14,s,12.5,'B')
 n=sum(r['status']=='empty' for r in g)
 text(605,y+14,str(n)+' из 96 пустых',12,'B',ink,'right')
 for k,r in enumerate(g):
  box(34+k*5.96,y+23,4.7,13,green if r['filled']=='5' else yellow,1)
for x,col,t in [(34,green,'Пять позиций'),(212,yellow,'Пустая выдача при первой попытке')]:
 box(x,486,11,11,col,2);text(x+17,496,t,12)
for i,line in enumerate([['Попытка','По 5 карточек','Пустые','Позиций','Доля пустых'],['Первая','283','5','1 415','1,74%'],['Последняя','288','0','1 440','0%']]):
 y=519+34*i
 box(34,y,572,33,'#EEF4F4' if not i else '#F8FAFA')
 for j,(x,s) in enumerate(zip([44,245,342,455,594],line)):
  text(x,y+21,s,12,'B' if not i or not j else 'A',ink,'right' if j else 'left')
box(34,638,572,115,'#FFF4DB',9)
text(48,663,'Авито',14,'B')
text(48,701,pct(promoted,490),26,'B','#874600')
text(48,727,'478 из 490 позиций',11,'B','#874600')
for i,s in enumerate([
 f'В {marked} из {len(av)} успешных попыток есть пометка «Продвинуто».',
 'В журнале у всех 490 позиций стоит is_ad = false.',
 'По правилам проекта для отмеченных позиций нужен',
 'статус is_ad = null. Пока их не перепроверили, считать',
 'первые пять карточек органическим топ-5 нельзя.']):
 text(200,660+i*18,s,12.5,maxwidth=393)
c.showPage()
head(3,'Проверка данных по площадкам','Источники — выгрузка API и результаты проверки нормализации, переданные командой 13.12.2026.')
text(34,118,'Архив и массовый сбор   /   S001–S120',17,'B',teal)
text(34,140,'В архиве 475 карточек, в новом сборе — 1 460 с учётом повторных попыток.',13,'A',muted)
kpis([('120','сценариев'),('403','попытки поиска'),('1 935','сохранённых карточек')])
text(34,276,'У скольких карточек есть ID исполнителя',19,'B')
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
text(34,540,'Один мастер может встретиться несколько раз. На Авито у всех 650 карточек есть',13)
text(34,559,'listing_id объявления. Для сравнения исполнителей по срезам нужен seller_id.',13)
text(34,586,'При расчёте повторов и индекса Жаккара 33 карточки без ID нужно учитывать',13)
text(34,605,'отдельно. Их нельзя автоматически считать новыми исполнителями.',13)
note(632,'Команда не обнаружила пропущенных или лишних карточек',[
'У всех 485 новых карточек Профи.ру пусты поля name и description. Полный текст',
'сохранён в extracted_text. В проверенных исходных страницах имя есть.',
'Нужно проверить привязку текста к профилю и убедиться, что для оценки',
'релевантности используется содержимое нужной анкеты.'])
c.showPage();c.save()
