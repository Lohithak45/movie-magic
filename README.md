# Movie Magic: Smart Movie Ticket Booking System

A cloud-based web app to search movies, select seats and book tickets, with email confirmation.

Live demo: http://moviemagic2026.duckdns.org (available while the server is running)

## Features
- User registration, login and logout
- Movie search by city and genre
- Seat selection with double-booking prevention
- Booking, cancellation and email notifications
- Admin management of movies and shows

## Technologies
HTML, CSS, JavaScript, Python Flask, boto3, Amazon EC2, DynamoDB, SNS, IAM, CloudWatch, Gunicorn, Nginx

## Architecture
Browser → Nginx → Gunicorn → Flask (on EC2) → DynamoDB and SNS → Email

## Project Structure
- `app.py`: routes and APIs
- `db.py`: DynamoDB operations
- `notifications.py`: SNS emails
- `config.py`: settings from environment variables
- `setup_aws.py`: creates DynamoDB tables and SNS topic
- `seed.py`: adds sample movies, shows and the admin account
- `templates/`, `static/`: frontend
- `deploy/`: Gunicorn service and Nginx config
- `tests/`: tests

## Run Locally
Needs Python 3 and configured AWS credentials.

```bash
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env    # then fill in your values
python setup_aws.py
python seed.py
python app.py
```

## Deploy on EC2 (Amazon Linux 2023)
Attach an IAM role with DynamoDB and SNS access, and open port 80.

```bash
sudo dnf install -y python3 python3-pip nginx git
sudo git clone https://github.com/Lohithak45/movie-magic.git /opt/movie-magic
sudo chown -R ec2-user:ec2-user /opt/movie-magic
cd /opt/movie-magic
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
nano .env
python seed.py
sed -i 's/^User=ubuntu/User=ec2-user/; s/^Group=www-data/Group=nginx/' deploy/movie-magic.service
sed -i 's/listen 80;/listen 80 default_server;/' deploy/nginx-movie-magic.conf
sudo cp deploy/movie-magic.service /etc/systemd/system/
sudo cp deploy/nginx-movie-magic.conf /etc/nginx/conf.d/movie-magic.conf
sudo systemctl daemon-reload
sudo systemctl enable --now movie-magic nginx
```
