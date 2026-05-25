#!/bin/bash

###############################################################################
# Return IQ - Deployment Script (Azure DevOps - Interactive Auth)
# Deploys backend using existing 'ubuntu' user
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
APP_NAME="return_iq_agentic_backend_app"
APP_USER="ubuntu"

GITHUB_REPO_URL="https://EmergingTechnologySolutions@dev.azure.com/EmergingTechnologySolutions/Returniq/_git/Returniq-Backend"
BRANCH_NAME="${BRANCH_NAME:-main}"


DEPLOY_DIR="/home/ubuntu/projects/hackathon/return-iq/backend"
LOG_DIR="$DEPLOY_DIR/logs"

PYTHON_VERSION="python3"
VENV_DIR="venv"

API_PORT=8080
API_HOST="127.0.0.1"

# =========================
# Helper functions
# =========================
print_info()    { echo -e "${GREEN}[INFO]${NC} $1"; }
print_warning() { echo -e "${YELLOW}[WARN]${NC} $1"; }
print_error()   { echo -e "${RED}[ERROR]${NC} $1"; }

check_root() {
    if [[ $EUID -ne 0 ]]; then
        print_error "Run this script with sudo"
        exit 1
    fi
}

# =========================
# Install dependencies
# =========================
install_dependencies() {
    print_info "Installing system dependencies..."

    apt-get update
    apt-get install -y \
        python3 python3-pip python3-venv python3-dev \
        git build-essential \
        libssl-dev libffi-dev \
        libopencv-dev python3-opencv \
        supervisor nginx curl

    systemctl enable supervisor
    systemctl start supervisor

    print_info "Dependencies installed"
}

# =========================
# Directory setup
# =========================
setup_directories() {
    print_info "Setting up directories..."

    mkdir -p "$DEPLOY_DIR" "$LOG_DIR"
    chown -R "$APP_USER:$APP_USER" "$DEPLOY_DIR"

    find "$DEPLOY_DIR" -type d -exec chmod 775 {} \;
    find "$DEPLOY_DIR" -type f -exec chmod 664 {} \;

    print_info "Directories ready"
}

# =========================
# Clone repository
# =========================
clone_repository() {
    print_info "Cloning repository..."

    cd "$DEPLOY_DIR"

    if [[ -d "$APP_NAME" ]]; then
        print_warning "Removing existing deployment"
        rm -rf "$APP_NAME"
    fi

    sudo -u "$APP_USER" git clone -b "$BRANCH_NAME" "$GITHUB_REPO_URL" "$APP_NAME"
    print_info "Repository cloned"
}

# =========================
# =========================
setup_virtualenv() {
    print_info "Setting up virtual environment..."

    cd "$DEPLOY_DIR/$APP_NAME"

    if [[ -d "$VENV_DIR" ]]; then
        print_warning "Removing existing virtual environment"
        rm -rf "$VENV_DIR"
    fi

    sudo -u "$APP_USER" $PYTHON_VERSION -m venv "$VENV_DIR"

    sudo -u "$APP_USER" bash <<EOF
source "$VENV_DIR/bin/activate"

python -m pip install --upgrade pip setuptools wheel
python -m pip install "gunicorn[standard]>=23.0.0"

EOF

    print_info "Virtual environment ready"
}

# =========================
# Python dependencies
# =========================
install_python_dependencies() {
    print_info "Installing Python dependencies..."

    cd "$DEPLOY_DIR/$APP_NAME"

    sudo -u "$APP_USER" bash <<EOF
source "$VENV_DIR/bin/activate"

if [[ -f "requirements.txt" ]]; then
    python -m pip install -r requirements.txt
else
    echo "No requirements.txt found"
fi

EOF

    print_info "Python dependencies installed"
}

# =========================
# Environment file
# =========================
setup_environment() {
    print_info "Setting up environment and config files..."

    # Config files directory on server
    CONFIG_DIR="/home/ubuntu/projects/hackathon/return-iq/backend/config_files"
    
    # Check if config directory exists
    if [[ ! -d "$CONFIG_DIR" ]]; then
        print_warning "Config directory not found: $CONFIG_DIR"
        print_warning "Please create $CONFIG_DIR and add .env file before deployment"
        print_error "Deployment cannot continue without configuration files"
        exit 1
    fi

    # Copy .env file from config_files to app directory
    if [[ -f "$CONFIG_DIR/.env" ]]; then
        print_info "Copying .env file from config directory..."
        cp "$CONFIG_DIR/.env" "$DEPLOY_DIR/$APP_NAME/.env"
        chown "$APP_USER:$APP_USER" "$DEPLOY_DIR/$APP_NAME/.env"
        chmod 600 "$DEPLOY_DIR/$APP_NAME/.env"
        print_info ".env file copied successfully"
    else
        print_error ".env file not found in $CONFIG_DIR"
        print_error "Please create .env file in config_files directory"
        exit 1
    fi

    # Copy any additional config files if they exist
    if [[ -f "$CONFIG_DIR/config.json" ]]; then
        print_info "Copying config.json..."
        cp "$CONFIG_DIR/config.json" "$DEPLOY_DIR/$APP_NAME/config.json"
        chown "$APP_USER:$APP_USER" "$DEPLOY_DIR/$APP_NAME/config.json"
    fi

    print_info "Configuration files setup complete"
}

# =========================
# Supervisor
# =========================
setup_supervisor() {
    print_info "Configuring Supervisor..."

    cat > /etc/supervisor/conf.d/return-iq-agentic-api.conf <<EOF
[program:return-iq-agentic-api]
directory=$DEPLOY_DIR/$APP_NAME
command=$DEPLOY_DIR/$APP_NAME/$VENV_DIR/bin/gunicorn -k uvicorn.workers.UvicornWorker -w 4 --timeout 120 --graceful-timeout 30 --keep-alive 5 -b $API_HOST:$API_PORT app.main:app
user=$APP_USER
autostart=true
autorestart=true
stopasgroup=true
killasgroup=true
stdout_logfile=$LOG_DIR/api-access.log
stderr_logfile=$LOG_DIR/api-error.log
environment=PATH="$DEPLOY_DIR/$APP_NAME/$VENV_DIR/bin"
EOF

    supervisorctl reread || true
    supervisorctl update || true
    
    # Stop if already running to ensure clean restart
    supervisorctl stop return-iq-agentic-api || true
    sleep 2

    # Start the service
    supervisorctl start return-iq-agentic-api

    # Wait for service to start
    sleep 4

    # Check if service is running
    status=$(supervisorctl status return-iq-agentic-api | awk '{print $2}')
    
    if [[ "$status" != "RUNNING" ]]; then
        print_error "Failed to start Supervisor service!"
        print_error "Last 30 lines of error log:"
        tail -n 30 "$LOG_DIR/api-error.log" || echo "No error log found"
        exit 1
    fi

    print_info "Supervisor configured and service is running"
}

# =========================
# Nginx
# =========================
setup_nginx() {
    print_info "Configuring Nginx..."

    cat > /etc/nginx/sites-available/return-iq-agentic-api <<EOF
server {
    listen 80;
    server_name genai-agentic-app.fcust.com;

    # Security headers
    add_header X-Content-Type-Options  nosniff always;
    add_header X-Frame-Options         DENY    always;
    add_header X-XSS-Protection        "1; mode=block" always;
    add_header Referrer-Policy         "strict-origin-when-cross-origin" always;

    # ── Backend API ─────────────────────────────────────────────────────────
    location /api/ {
        client_max_body_size 50M;

        proxy_connect_timeout 300s;
        proxy_send_timeout    300s;
        proxy_read_timeout    300s;
        proxy_buffering       off;

        proxy_pass http://127.0.0.1:$API_PORT;
        proxy_http_version 1.1;
        proxy_set_header Host              \$host;
        proxy_set_header X-Real-IP         \$remote_addr;
        proxy_set_header X-Forwarded-For   \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    # ── Health probe (proxied directly to FastAPI) ───────────────────────────
    location = /health {
        proxy_pass http://127.0.0.1:$API_PORT/health;
        proxy_http_version 1.1;
        proxy_set_header Host            \$host;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        access_log off;
    }

    # ── Frontend (Next.js) ───────────────────────────────────────────────────
    location / {
        proxy_pass http://127.0.0.1:3000;
        proxy_http_version 1.1;
        proxy_set_header Upgrade           \$http_upgrade;
        proxy_set_header Connection        "upgrade";
        proxy_set_header Host              \$host;
        proxy_set_header X-Real-IP         \$remote_addr;
        proxy_set_header X-Forwarded-For   \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
    }

    access_log $LOG_DIR/nginx-access.log;
    error_log  $LOG_DIR/nginx-error.log;
}
EOF

    ln -sf /etc/nginx/sites-available/return-iq-agentic-api /etc/nginx/sites-enabled/return-iq-agentic-api
    rm -f /etc/nginx/sites-enabled/default

    nginx -t
    systemctl restart nginx

    print_info "Nginx configured"
}

# =========================
# Health check
# =========================
health_check() {
    print_info "Performing health check..."

    sleep 5
    STATUS=$(curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:$API_PORT/health" || echo "000")

    if [[ "$STATUS" == "200" ]]; then
        print_info "API is healthy — GET /health → HTTP 200"
    else
        print_error "API unhealthy (HTTP $STATUS) — check $LOG_DIR/api-error.log"
        exit 1
    fi
}

# =========================
# Summary
# =========================
display_summary() {
    echo ""
    echo "======================================="
    print_info "Deployment completed successfully"
    echo "======================================="
    echo "App directory : $DEPLOY_DIR/$APP_NAME"
    echo "Logs          : $LOG_DIR"
    echo "API           : http://<server-ip>:$API_PORT"
    echo "Via Nginx     : http://<server-ip>"
    echo ""
}

# =========================
# Main
# =========================
main() {
    print_info "Starting return_iq Agentic Backend Deployment"

    check_root
    install_dependencies
    setup_directories
    clone_repository
    setup_virtualenv
    install_python_dependencies
    setup_environment
    setup_supervisor
    setup_nginx
    health_check
    display_summary
}

main
