"""Add Products to existing brand home navigation without rebuilding any site.

Input files: <domain>-es.html and <domain>-en.html, read from live SFTP first.
Output retains all bytes except the explicit insertion into primary navigation.
Publisher must compare live files to input hashes immediately before uploading.
"""
import argparse
import re
from pathlib import Path


def transform(content: bytes, domain: str, en: bool) -> bytes:
    brand = {"innerchispa.us":"innerchispa", "pcdoctor.ai":"pcdoctor", "creatorcore.ai":"creatorcore"}[domain]
    target = "https://www.innerchispa.us/commerce/" + ("en/" if en else "") + "?brand=" + brand
    entry = ('<a href="'+target+'" data-commerce-entry="true">'+('Products' if en else 'Productos')+'</a>').encode()
    if b'data-commerce-entry="true"' in content:
        raise ValueError("Commerce link already exists; reconcile current source")
    count = 0
    def nav(match):
        nonlocal count
        tag = match.group()
        if any(token in tag.lower() for token in (b'primary-nav', b'main-nav', b'desktop-nav', b'mobile-menu')):
            count += 1
            return tag + entry
        return tag
    result = re.sub(rb'<nav\b[^>]*>', nav, content)
    if count != (2 if domain == 'pcdoctor.ai' else 1):
        raise ValueError('Unexpected primary navigation structure')
    return result


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source',type=Path);parser.add_argument('output',type=Path)
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    for domain in ('innerchispa.us','pcdoctor.ai','creatorcore.ai'):
        for lang in ('es','en'):
            name=domain+'-'+lang+'.html'
            (args.output/name).write_bytes(transform((args.source/name).read_bytes(),domain,lang=='en'))
