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

## Installation and execution
The commands below are for local setup and Ubuntu. On Amazon Linux, use user `ec2-user`, group `nginx`, and put the Nginx config in `/etc/nginx/conf.d/`.
