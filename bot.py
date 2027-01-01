# Compatibility with old BotHost entrypoint; no legacy bot is launched.
from intelligence.service import main
if __name__ == "__main__":
    main()
