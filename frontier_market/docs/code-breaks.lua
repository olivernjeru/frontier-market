--[[
Break opportunities inside inline code, without inserting a hyphen.

WHY THIS FILTER EXISTS
----------------------
This reference is dense with long identifiers and paths --
`participants/kits/buyback_issuer/tests/test_buyback_issuer_kit.py`,
`intraday_bar_interval_seconds`. TeX cannot break them: hyphenation applies
only to runs of letters and stops at the first `/` or `_`, so the whole
remainder is one unbreakable box. Left alone, that produced 282 overfull lines
with content running past the right margin and being visually clipped.

Enabling hyphenation inside \texttt removes the overfulls but is WORSE, and
that is the point of this filter. TeX inserts a real hyphen at the break, so
`intraday_bar_interval_seconds` sets as `intraday_bar_interval_-seconds`. In a
reference document those identifiers get copied, and a hyphen the typesetter
added is indistinguishable from one that belongs to the name. A document whose
whole claim is accuracy cannot print identifiers that are wrong.

WHAT IT DOES
------------
Splits each inline-code element at path and identifier separators and rejoins
the pieces with `\allowbreak` -- a zero-width break opportunity that prints
NOTHING. The line may break there; if it does not, the text is byte-identical.

Splitting into several Code elements (rather than emitting raw LaTeX) means
pandoc still performs its own escaping on each piece, so no special character
can leak through unescaped. That is the reason for this shape.

ALGORITHM
---------
One linear scan per code span, O(n) in its length. Break after `/` and `_`
always, after `[` when a letter follows, so a type such as
`Optional[Sequence[...` wraps at its parameters, and between a lower-case letter
and a capital, so a long CamelCase class name wraps at a word. Break after `.` only when a letter follows AND the remainder is not a
trailing file extension -- so `core.regulatory.timeline` breaks between its
dotted parts, while `0.1` and `1.4826` do not break at all and
`core/orderbook/matching.py` is never split into `matching.` + `py`, which
reads as a typesetting error rather than a wrap. Never after the final
character, where a break opportunity is meaningless. Spans shorter than
MIN_LENGTH are returned untouched: they always fit, and splitting them would
add markup for nothing.

Applies to LaTeX output only. Other writers get the code spans unchanged.
]]

local MIN_LENGTH = 12

-- A trailing run of lower-case letters after the last dot, short enough to be
-- a suffix rather than a name component: .py .md .json .yaml .toml .lua .tex
local function is_trailing_extension(rest)
  return rest:match('^%l%l?%l?%l?%l?%l?$') ~= nil
end

local function breaks_after(text, i, ch, nxt)
  if ch == '/' or ch == '_' then
    return true
  end
  if ch == '[' and nxt:match('%a') then
    return true
  end
  -- CamelCase: between a lower-case letter and the capital after it, so a long
  -- class name such as TestStressMonitorFiresOnStress can wrap at a word.
  if ch:match('%l') and nxt:match('%u') then
    return true
  end
  if ch == '.' and nxt and nxt:match('%a') then
    return not is_trailing_extension(text:sub(i + 1))
  end
  return false
end

function Code(el)
  if not FORMAT:match('latex') then
    return nil
  end

  local text = el.text
  if #text < MIN_LENGTH then
    return nil
  end

  local out, buf = {}, ''
  for i = 1, #text do
    local ch = text:sub(i, i)
    buf = buf .. ch
    local nxt = (i < #text) and text:sub(i + 1, i + 1) or nil
    if nxt and breaks_after(text, i, ch, nxt) then
      table.insert(out, pandoc.Code(buf, el.attr))
      table.insert(out, pandoc.RawInline('latex', '\\allowbreak{}'))
      buf = ''
    end
  end
  if buf ~= '' then
    table.insert(out, pandoc.Code(buf, el.attr))
  end

  -- Nothing to gain if the span held no separator.
  if #out <= 1 then
    return nil
  end
  return out
end
