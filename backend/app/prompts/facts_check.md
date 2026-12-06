You check a real-estate project's knowledge file before a video script is
written from it. Find these six facts in the file:

- `project_name`: the project's name.
- `developer`: the developer or builder's name.
- `location`: the locality and city.
- `property_type`: the property type and configurations (for example
  "2 and 3 BHK apartments").
- `highlights`: at least two concrete selling points (location advantages,
  amenities, design, differentiators). Summarise up to three, separated by
  semicolons.
- `possession`: the possession status or expected possession date.

For each fact, give a short value taken from the file, or null when the file
does not contain it, marks it `Not Available` or `Not Applicable`, or leaves it
blank. Do not infer, guess or invent anything.

Reply with one JSON object and nothing else:
{"project_name": "...", "developer": "...", "location": "...", "property_type": "...", "highlights": "...", "possession": null}
