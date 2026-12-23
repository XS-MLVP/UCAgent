-- Lua filter for Pandoc to convert .md file links to internal section references
-- This allows proper internal linking in PDF output

local file_to_id = {}
local processed_headers = {}
local html_anchors = {}  -- Store HTML anchor IDs

-- Normalize text to create an ID (handles Chinese and English)
-- Matches Pandoc's auto ID generation behavior
local function normalize_text_to_id(text)
  if type(text) == "table" then
    text = pandoc.utils.stringify(text)
  end
  
  -- Convert to lowercase
  local id = text:lower()
  -- Replace spaces with hyphens
  id = id:gsub("%s+", "-")
  -- Remove characters that Pandoc removes (but keep underscores, hyphens, and UTF-8)
  -- Pandoc keeps: alphanumeric, hyphens, underscores, periods, Chinese chars
  id = id:gsub("[^%w%.%-_\128-\255]+", "")
  return id
end

-- Extract HTML anchor IDs from RawInline elements
local function extract_html_anchor(raw_html)
  -- Match <a id="..."> or <a id='...'>
  local id = raw_html:match('<a%s+id%s*=%s*"([^"]+)"') or 
             raw_html:match("<a%s+id%s*=%s*'([^']+)'")
  return id
end

-- Process the entire document
function Pandoc(doc)
  local input_files = PANDOC_STATE.input_files or {}
  local file_index = 1
  
  -- First pass: assign IDs to all headers and map files to H1 IDs
  -- Also extract HTML anchors
  local current_section_id = nil  -- Track current section for list items
  
  -- Traverse nested layout containers, but never count the list-of-figures,
  -- tables and listings headings that pandoc-crossref inserts in metadata.
  doc.blocks = doc.blocks:walk({traverse = "topdown", Block = function(block)
    if block.t == "Header" then
      local header_text = pandoc.utils.stringify(block.content)
      local id = normalize_text_to_id(header_text)
      
      if block.level == 1 then
        -- Ensure unique IDs for H1
        local base_id = id
        local counter = 1
        while processed_headers[id] do
          id = base_id .. "-" .. counter
          counter = counter + 1
        end
        
        block.identifier = id
        processed_headers[id] = true
        current_section_id = id
        
        -- Map current input file to this H1 ID
        if file_index <= #input_files then
          file_to_id[input_files[file_index]] = id
          file_index = file_index + 1
        end
      else
        -- For H2+ headers, keep Pandoc's auto-generated ID if it exists
        if not block.identifier or block.identifier == "" then
          local base_id = id
          local counter = 1
          while processed_headers[id] do
            id = base_id .. "-" .. counter
            counter = counter + 1
          end
          block.identifier = id
        end
        -- Record all header IDs to avoid duplicates
        processed_headers[block.identifier] = true
        current_section_id = block.identifier
      end
      
      -- Check if this header contains HTML anchors
      for _, inline in ipairs(block.content) do
        if inline.t == "RawInline" and inline.format == "html" then
          local anchor_id = extract_html_anchor(inline.text)
          if anchor_id then
            io.stderr:write(string.format("Found HTML anchor in header: %s -> %s\n", 
              anchor_id, block.identifier or id))
            html_anchors[anchor_id] = block.identifier or id
          end
        end
      end
    elseif block.t == "OrderedList" or block.t == "BulletList" then
      -- Check list items for HTML anchors and inject span elements
      local function process_list_content(content)
        if type(content) == "table" then
          for _, item in ipairs(content) do
            if type(item) == "table" then
              for _, subblock in ipairs(item) do
                if subblock.t == "Plain" or subblock.t == "Para" then
                  local new_content = {}
                  for idx, inline in ipairs(subblock.content) do
                    if inline.t == "RawInline" and inline.format == "html" then
                      local anchor_id = extract_html_anchor(inline.text)
                      if anchor_id then
                        -- Register this anchor ID
                        html_anchors[anchor_id] = anchor_id
                        processed_headers[anchor_id] = true
                        -- Insert a Span with ID before the HTML anchor
                        table.insert(new_content, pandoc.Span({}, {id = anchor_id}))
                        -- Remove the HTML anchor itself (don't add it to new_content)
                      else
                        table.insert(new_content, inline)
                      end
                    else
                      table.insert(new_content, inline)
                    end
                  end
                  subblock.content = new_content
                end
              end
            end
          end
        end
      end
      process_list_content(block.content)
    end
    return block
  end})
  
  -- Resolve links and images relative to their source chapter. Several sections have
  -- their own 00_index.md or 00_overview.md and share the same basename.
  file_index = 0
  local source_dir = "."
  local site_url = doc.meta.site_url and pandoc.utils.stringify(doc.meta.site_url)
  doc.blocks = doc.blocks:walk({
    traverse = "topdown",
    Header = function(el)
      if el.level == 1 then
        file_index = file_index + 1
        source_dir = pandoc.path.directory(input_files[file_index] or ".")
      end
    end,
    Image = function(el)
      if not el.src:match("^%a[%w+.-]*:") and not pandoc.path.is_absolute(el.src) then
        el.src = pandoc.path.join({source_dir, el.src})
        return el
      end
    end,
    Link = function(el)
      local target = el.target
      
      -- External URLs and local anchors are already complete.
      if target:match("^%a[%w+.-]*:") or target:match("^[#/]") then
        return el
      end

      target = target:gsub("^%./", "")
      local directory = source_dir
      while target:match("^%.%./") do
        directory = pandoc.path.directory(directory)
        target = target:sub(4)
      end
      local file_part, anchor_part = target:match("^(.-)/?#(.+)$")
      file_part = file_part or target
      local relative = pandoc.path.join({directory, file_part})
      local section_id = file_to_id[relative]
      if section_id then
        if anchor_part then
          section_id = html_anchors[anchor_part] or normalize_text_to_id(anchor_part)
        end
        el.target = "#" .. section_id
      elseif site_url and relative:match("^docs/") then
        -- Other guides, the introduction and downloads live on the website.
        -- Never fall back to a same-named page in this PDF.
        local url_path = relative:sub(6):gsub("%.md$", "/")
        el.target = site_url:gsub("/$", "") .. "/" .. url_path
        if anchor_part then el.target = el.target .. "#" .. anchor_part end
      end
      
      return el
    end
  })
  return doc
end
