## Offline opening names

The [Lichess chess-openings contributors](https://github.com/lichess-org/chess-openings/tree/48a8c0e733facfdc9a3723fe882e51ec28014074) publish their collection under [CC0 1.0](https://github.com/lichess-org/chess-openings/blob/48a8c0e733facfdc9a3723fe882e51ec28014074/COPYING.txt). Revision `48a8c0e733facfdc9a3723fe882e51ec28014074` was checked on 26 December 2026.

The bundled UTF-8 TSV contains 3,865 distinct named positions. Each row pairs the EPD position after a source line with its ECO code and English name. PlyKeep labels a saved game by the last matching position, with the side to move, castling rights and legal en passant captures included. Move orders can transpose. An opening label describes the position reached and says nothing about the quality of play.

The app reads the file locally. To verify the data independently, run `python tools/build_openings.py --fetch` from the repository with the project environment active. This maintenance command checks SHA-256 digests of the five pinned source files and replays every line. Alternatively use `--source-dir PATH` with the original files. Add `--write` to regenerate the bundled file.
