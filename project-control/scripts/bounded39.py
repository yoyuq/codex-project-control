"""Bound a style repair to exactly one inline style region."""
import re
def style(page):
    parts=re.findall(r'<style>.*?</style>',page,re.S|re.I)
    if len(parts)!=1:raise ValueError('需要唯一内联样式')
    return parts[0]
def merge(page,block):
    before=style(page)
    if style(block)!=block or re.search(r'<|@import|url\s*\(',block[7:-8],re.I):raise ValueError('样式越界')
    return page.replace(before,block,1)
