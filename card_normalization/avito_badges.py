"""Read promotion labels inside individual listings on saved Avito search pages."""
from html.parser import HTMLParser
import re
from urllib.parse import urlsplit


VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link",
             "meta", "param", "source", "track", "wbr"}


class AvitoItems(HTMLParser):
    def __init__(self):
        super().__init__()
        self.stack = []
        self.items = {}

    def handle_starttag(self, tag, attrs):
        if tag in VOID_TAGS:
            return
        attrs = dict(attrs)
        _, item, in_popup = self.stack[-1] if self.stack else (None, None, False)
        if attrs.get("data-marker") == "item" and attrs.get("data-item-id"):
            item = attrs["data-item-id"]
            if item in self.items:
                raise ValueError("Duplicate Avito item ID")
            self.items[item] = False
            in_popup = False
        self.stack.append((tag, item, in_popup or attrs.get("aria-haspopup") == "true"))

    def handle_endtag(self, tag):
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.stack and data.strip() == "Продвинуто":
            tag, item, in_popup = self.stack[-1]
            if tag == "span" and item is not None and in_popup:
                self.items[item] = True


def badges_for_results(html, results):
    parser = AvitoItems()
    parser.feed(html.decode("utf-8-sig"))
    parser.close()
    labels = {}
    for result in results:
        path = urlsplit(result.get("url") or "").path
        match = re.search(r"_([0-9]+)$", path)
        listing = match.group(1) if match else None
        if listing not in parser.items:
            if result.get("is_ad") is False:
                raise ValueError("Avito result could not be matched to the saved search HTML")
            continue
        if parser.items[listing]:
            labels[result["row_id"]] = "Продвинуто"
    return labels
