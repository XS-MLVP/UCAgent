-- Group pages under the selected guide's numbered MkDocs chapters. Run after link
-- resolution, which relies on exactly one original H1 per input file.
function Pandoc(doc)
  local chapters
  for _, section in ipairs(doc.meta.nav) do
    local _, pages = next(section)
    if pandoc.utils.type(pages) == "List" then
      local _, overview = next(pages[1])
      if "docs/" .. pandoc.utils.stringify(overview) == PANDOC_STATE.input_files[1] then
        chapters = pages
        break
      end
    end
  end
  assert(chapters, "Expected the first input to be a guide overview in mkdocs.yml")

  local starts, topics = {}, {}
  -- A chapter may contain a handbook of its own: an overview followed by
  -- groups of pages. Keep those groups under the overview in the outline.
  local function collect_topics(entries, depth, topic)
    for _, entry in ipairs(entries) do
      local title, target = next(entry)
      if pandoc.utils.type(target) == "List" then
        collect_topics(target, depth + 1, depth == 1 and {title = title} or topic)
      elseif topic then
        topics["docs/" .. pandoc.utils.stringify(target)] = topic
      end
    end
  end

  for _, entry in ipairs(chapters) do
    local title, target = next(entry)
    local number = title:match("^(%d+)%s")
    if number then
      local grouped = pandoc.utils.type(target) == "List"
      if grouped then collect_topics(target, 0) end
      while pandoc.utils.type(target) == "List" do
        target = select(2, next(target[1]))
      end
      local first = pandoc.utils.stringify(target)
      starts["docs/" .. first] = {title = title, number = number, grouped = grouped}
    end
  end

  local index, grouped, topic = 0, false, nil
  doc.blocks = doc.blocks:walk({traverse = "topdown", Header = function(header)
    local blocks = pandoc.Blocks({})
    if header.level == 1 then
      index = index + 1
      if index == 1 then doc.meta.title = header.content end
      local file = PANDOC_STATE.input_files[index]
      local chapter = starts[file]
      if topic ~= topics[file] then
        if topic then blocks:insert(pandoc.RawBlock("latex", "\\end{guidetopic}")) end
        topic = topics[file]
        if topic then
          blocks:insert(pandoc.RawBlock("latex", "\\begin{guidetopic}"))
          blocks:insert(pandoc.Header(3, topic.title, {id = "topic-" .. index}))
        end
      end
      if chapter then
        grouped = chapter.grouped
        blocks:insert(pandoc.RawBlock("latex", "\\clearpage"))
        if grouped then
          blocks:insert(pandoc.Header(1, chapter.title, {id = "chapter-" .. chapter.number}))
        else
          -- A standalone page is itself a chapter. Keep its existing link target.
          header.content = pandoc.Inlines(chapter.title)
        end
      end
    end
    -- ctexart's deepest linkable heading is subparagraph (level 5).
    if topic then
      header.level = math.min(header.level + 3, 5)
    elseif grouped then
      header.level = header.level + 1
    end
    blocks:insert(header)
    return blocks
  end})
  if topic then doc.blocks:insert(pandoc.RawBlock("latex", "\\end{guidetopic}")) end
  assert(index == #PANDOC_STATE.input_files, "Expected one top-level heading per page")
  doc.blocks:insert(1, pandoc.RawBlock("latex", "\\clearpage"))
  return doc
end
