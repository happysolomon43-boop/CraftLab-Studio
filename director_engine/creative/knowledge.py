"""Context-sensitive retrieval of film-craft cards."""
from pathlib import Path
import re
from reference_engine.common import read
from .contracts import need,integer

LIB=Path(__file__).with_name('knowledge.json')

def retrieve(query='',limit=12):
    integer(limit,1,24,'knowledge budget')
    cards=read(LIB)['cards']; words=set(re.findall(r'[a-z]+',query.casefold()))
    mandatory=[c for c in cards if c['core']]
    need(len(mandatory)<=limit,'knowledge budget smaller than core')
    rest=[c for c in cards if not c['core']]
    rest.sort(key=lambda c:(-len(words & set(c['tags'])),c['id']))
    return [{k:v for k,v in c.items() if k!='sources'} for c in mandatory+rest[:limit-len(mandatory)]]
