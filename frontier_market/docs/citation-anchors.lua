--[[
Keep each citation anchor on its entry's first line.

WHY THIS FILTER EXISTS
----------------------
An entry under References opens with an empty anchor, []{#ref-nash1950}, and
every citation of the work links to it. Pandoc writes that anchor as
\phantomsection between paragraphs (TeX's vertical mode), and a page break can
fall between the anchor and the entry's first line. A click on the citation
then lands at the foot of the previous page. \leavevmode starts the paragraph
first, so the anchor is set on the line it names.

The design and sources documents, read on GitHub, open each entry with an HTML
anchor instead, <a name="ref-nash1950"></a>, which GitHub renders as a link
target. Pandoc reads it as two raw HTML pieces that the LaTeX writer drops, so
the links to it would point nowhere. This filter reads that pair as the same
anchor.

WHAT IT DOES
------------
In LaTeX output, a paragraph that starts with an empty Span whose identifier
starts with "ref-", or with the raw HTML pair <a name="ref-..."></a>, has that
start replaced by \leavevmode\phantomsection\label{<id>}. Every other
paragraph, and every other writer, is left unchanged. One check per paragraph.
]]

local function html_anchor(el)
  local open, close = el.content[1], el.content[2]
  if open and close and open.t == 'RawInline' and close.t == 'RawInline'
      and open.format == 'html' and close.format == 'html'
      and close.text == '</a>' then
    return open.text:match('^<a name="(ref%-[^"]+)">$')
  end
  return nil
end

function Para(el)
  if not FORMAT:match('latex') then
    return nil
  end
  local id, used = nil, 0
  local first = el.content[1]
  if first and first.t == 'Span' and #first.content == 0
      and first.identifier:match('^ref%-') then
    id, used = first.identifier, 1
  else
    id = html_anchor(el)
    used = id and 2 or 0
  end
  if not id then
    return nil
  end
  for _ = 1, used do
    el.content:remove(1)
  end
  el.content:insert(1, pandoc.RawInline('latex',
    '\\leavevmode\\phantomsection\\label{' .. id .. '}'))
  return el
end
