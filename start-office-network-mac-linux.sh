#!/bin/sh
cd "$(dirname "$0")"
KIOSK_BIND=0.0.0.0 python3 server.py
