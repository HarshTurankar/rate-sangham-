"""Experimental single-distributor HTTP test. No copied cookies required."""
import re
import sys
from decimal import Decimal
from pathlib import Path
from urllib.parse import urljoin
import xml.etree.ElementTree as ET
import requests
from bs4 import BeautifulSoup

URL = 'https://cx.indianoil.in/webcenter/portal/Customer/pages_productprice'


def parse_prices(xml):
    root = ET.fromstring(xml)
    rows = []
    for update in root.findall('.//update'):
        soup = BeautifulSoup(update.text or '', 'html.parser')
        for row in soup.select('table#example tbody tr'):
            cells = row.find_all('td')
            if len(cells) >= 3:
                rows.append((cells[1].get_text(' ', strip=True), Decimal(cells[2].get_text(strip=True).replace(',', ''))))
    return rows


class Client:
    def __init__(self):
        self.session = requests.Session()
        self.session.headers.update({'User-Agent': 'IOCLPriceTest/0.1', 'Accept': '*/*'})
        self.fields = {}
        self.options = {}
        self.page = '0'

    def open(self):
        r = self.session.get(URL, timeout=45)
        r.raise_for_status()
        soup = BeautifulSoup(r.text, 'html.parser')
        form = soup.find('form', id='f1')
        if not form:
            raise RuntimeError('Initial form missing; stop and inspect the source page.')
        self.url = urljoin(r.url, form.get('action') or URL)
        self.fields = {i['name']: i.get('value', '') for i in form.select('input[name]') if i.get('type') == 'hidden'}
        self.window = self.fields.get('Adf-Window-Id')
        if not self.window or not self.fields.get('javax.faces.ViewState'):
            raise RuntimeError('Fresh window ID or ViewState missing.')
        m = re.search(r'setPageStateId\([\"\']([^\"\']+)', r.text)
        if m:
            self.page = m.group(1)
        self.selects = {suffix: next((x for x in form.find_all('select') if x.get('name', '').endswith(':' + suffix)), None) for suffix in ('soc2', 'soc3', 'soc1')}
        if any(x is None for x in self.selects.values()):
            raise RuntimeError('Expected location dropdowns missing.')
        self.names = {k: v['name'] for k, v in self.selects.items()}
        self.region = self.names['soc2'].rsplit(':', 1)[0]
        self.button = self.region + ':b1'
        if not soup.find(id=self.button):
            raise RuntimeError('Expected SEARCH button missing.')
        for k, select in self.selects.items():
            self.options[k] = {o.get('value', ''): o.get_text(strip=True) for o in select.find_all('option')}
            self.fields[self.names[k]] = ''
        print('Fresh form loaded.')

    def submit(self, event, label, action=False):
        payload = dict(self.fields)
        payload.update({'Adf-Window-Id': self.window, 'Adf-Page-Id': self.page, 'event': event})
        event_xml = '<m xmlns="http://oracle.com/richClient/comm">'
        if not action:
            event_xml += '<k v="autoSubmit"><b>1</b></k><k v="suppressMessageShow"><s>true</s></k>'
        event_xml += '<k v="type"><s>' + ('action' if action else 'valueChange') + '</s></k></m>'
        payload['event.' + event] = event_xml
        payload['oracle.adf.view.rich.PROCESS'] = self.region + ',' + event if action else event
        r = self.session.post(self.url, params={'Adf-Window-Id': self.window, 'Adf-Page-Id': self.page}, data=payload, headers={'Origin': 'https://cx.indianoil.in', 'Referer': URL, 'adf-rich-message': 'true'}, timeout=45)
        print(label + ': HTTP ' + str(r.status_code))
        r.raise_for_status()
        # Keep diagnostic responses on your computer; they can contain page-state tokens.
        # Session tokens remain in memory; responses are not written to disk.
        try:
            root = ET.fromstring(r.text)
        except ET.ParseError:
            raise RuntimeError('Expected XML was not returned. Source may have returned a block page.')
        if root.tag != 'partial-response' or root.find('.//redirect') is not None or root.find('.//error') is not None:
            raise RuntimeError('Server returned a redirect/error instead of the expected update.')
        for update in root.findall('.//update'):
            if update.get('id') == 'javax.faces.ViewState':
                self.fields['javax.faces.ViewState'] = update.text or ''
            fragment = BeautifulSoup(update.text or '', 'html.parser')
            for k, name in self.names.items():
                select = fragment.find('select', attrs={'name': name})
                if select:
                    self.options[k] = {o.get('value', ''): o.get_text(strip=True) for o in select.find_all('option')}
        m = re.search(r'setPageStateId\([\"\']([^\"\']+)', r.text)
        if m:
            self.page = m.group(1)
        return r.text

    def choose(self, key, value, label):
        if value not in self.options[key]:
            raise RuntimeError(label + ' is not present in the returned dropdown; stopping.')
        if self.fields.get(self.names[key]) == value:
            return False
        self.fields[self.names[key]] = value
        self.submit(self.names[key], label)
        return True

