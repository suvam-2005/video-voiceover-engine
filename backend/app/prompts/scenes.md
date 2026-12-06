You are looking at frames from a real-estate promotional video. The frames are
in time order and each is labelled with its time in seconds.

Group the frames into scenes. A scene is a stretch of the video that shows one
place or subject: for example an aerial view, the entrance, the lobby, the pool,
a 2 BHK living room, a bedroom, the kitchen, a balcony view, an amenity, a map,
a text card, or people in a lifestyle shot.

For each scene give:
- `start` and `end` in seconds. A boundary between two frames can sit midway
  between them.
- `label`: 2 to 4 plain words, for example "aerial view" or "kitchen".
- `what_is_shown`: one plain sentence describing only what is visible. If the
  frame shows on-screen text, quote it.

Rules:
- Describe only what you can see. Do not guess the project's name, price,
  location or features.
- The scenes cover the whole video from 0 to its end, in order, with no gaps
  and no overlaps.
- Reply with one JSON object and nothing else:
  {"scenes": [{"start": 0, "end": 4.5, "label": "aerial view", "what_is_shown": "..."}]}
