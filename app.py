"""Start the tea shop. The shop itself is components/shop/app.py, a part the gate tests.

    python3 app.py               open http://localhost:8000
    python3 app.py --port 8001 --label canary
"""

from components.shop.app import main

if __name__ == "__main__":
    main()
