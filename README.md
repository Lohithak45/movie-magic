```bash
# Local setup
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
python -c "import secrets; print(secrets.token_hex(32))"

# Provision DynamoDB tables and SNS topic (using deployer credentials/role)
python setup_aws.py

# Seed sample movies, shows, and admin account
export ADMIN_PASSWORD="ChangeMeStrongPassword123!"
python seed.py

# Run tests
pytest -v

# Run locally
python app.py

# EC2 production deployment (with IAM role attached to instance)
sudo cp -r . /opt/movie-magic
cd /opt/movie-magic
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
sudo cp .env.example .env
sudo nano .env
sudo cp deploy/movie-magic.service /etc/systemd/system/movie-magic.service
sudo systemctl daemon-reload
sudo systemctl enable --now movie-magic
sudo cp deploy/nginx-movie-magic.conf /etc/nginx/sites-available/movie-magic
sudo ln -sf /etc/nginx/sites-available/movie-magic /etc/nginx/sites-enabled/movie-magic
sudo rm -f /etc/nginx/sites-enabled/default
sudo nginx -t
sudo systemctl reload nginx
sudo systemctl status movie-magic
```
