# {title}

A living world and a small game that runs on it, made with
[Questless](https://github.com/Adiezc/questless).

```bash
questless serve
```

Then open http://localhost:8777. Stop it with Ctrl+C.

## What's here

| | |
|---|---|
| `world.toml` | The world: its goods, jobs, places, prices and troubles |
| `game/` | The game: one page, one style sheet and one script, with nothing to install or build |

## Change something

1. **The troubles.** At the bottom of `world.toml`, move a disaster to another day or make it
   worse. Restart, and different people need different things.
2. **The names.** Rename a good or a job. The game reads every name from the world, so it follows.
3. **The game.** Edit `game/game.js` and reload the page. Everything it knows comes from a few web
   addresses, and any engine that can make a web request can use the same ones.

Try the balance of your world without playing it:

```bash
questless check world.toml                # does it hold up, on several seeds?
questless run world.toml --brief          # every job it would post
```

## Keep a world going

```bash
questless serve --save my-save.json      # carry on where you stopped
questless serve --day-every 60           # a day passes every minute, played or not
```

## Share it

```bash
questless web                            # writes web/, a page that needs no server
python -m http.server --directory web    # try it at http://localhost:8000
```

Put `web/` on any host for plain files, and people can play in a browser, on a phone too.

## Guides

- [Make your own world](https://github.com/Adiezc/questless/blob/main/docs/MAKE_A_WORLD.md)
- [Connect a game](https://github.com/Adiezc/questless/blob/main/docs/GAME_API.md)

This folder comes from Questless, which is MIT licensed: use it, change it and sell what you make
with it, and keep the copyright line at the top of the files you copy. A credit is welcome and not
required.
