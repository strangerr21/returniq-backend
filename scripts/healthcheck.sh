#!/bin/bash

###############################################################################
# Return IQ Agentic-api Backend - Health Check Script
# Exit codes:
#   0 = Healthy
#   1 = Unhealthy
###############################################################################

set -Eeuo pipefail

# =========================
# Color codes
# =========================
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

# =========================
# Configuration
# =========================
API_URL="${API_URL:-http://127.0.0.1:8080}"
SUPERVISOR_SERVICE="return-iq-agentic-api"
TIMEOUT=5
MAX_PRODUCTS=10

# =========================
# Helper functions
# =========================
print_info()    { echo -e "${GREEN}[INFO]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARN]${NC} $1"; }
print_error()   { echo -e "${RED}[ERROR]${NC} $1"; }

# =========================
# Check Supervisor service
# =========================
check_supervisor() {
    if ! command -v supervisorctl >/dev/null 2>&1; then
        print_error "Supervisor not found"
        return 1
    fi

    status=$(supervisorctl status "$SUPERVISOR_SERVICE" 2>/dev/null | awk '{print $2}')

    if [[ "$status" == "RUNNING" ]]; then
        print_info "Supervisor service '$SUPERVISOR_SERVICE' is running"
        return 0
    else
        print_error "Supervisor service '$SUPERVISOR_SERVICE' is NOT running"
        return 1
    fi
}

# =========================
# Check API
# =========================
check_api() {
    if ! command -v curl >/dev/null 2>&1; then
        print_warning "curl not installed, skipping API check"
        return 0
    fi

    http_code=$(curl -s -o /tmp/_hc_body.json -w "%{http_code}" \
        --connect-timeout "$TIMEOUT" --max-time "$TIMEOUT" \
        "$API_URL/health" || echo "000")

    if [[ "$http_code" == "200" ]]; then
        body=$(cat /tmp/_hc_body.json 2>/dev/null || echo "")
        print_info "API health check passed (HTTP 200): $body"
        return 0
    else
        print_error "API health check failed (HTTP $http_code) — endpoint: $API_URL/health"
        return 1
    fi
}

# =========================
# Main health check
# =========================
main() {
    exit_code=0

    check_supervisor || exit_code=1
    check_api        || exit_code=1

    if [[ "$exit_code" -eq 0 ]]; then
        print_info "HEALTHY: Return IQ Agentic Backend is operational"
    else
        print_error "UNHEALTHY: Return IQ  Agentic Backend has issues"
    fi

    exit "$exit_code"
}

main
