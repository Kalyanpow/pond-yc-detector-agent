
Autonomous YC & Speedrun Early Detection Agent
An automated monitoring bot designed to detect early founder signals from X (Twitter) and LinkedIn alongside official Y Combinator and Speedrun startup directory listings.

Features

• 4-Source Continuous Surveillance: Monitors YC Directory, Speedrun, X, and LinkedIn.

• Persistent State: Prevents duplicate alerts using SQLite database storage.

• Slack Integration: Posts structured Block Kit alert cards directly to a specified channel.

• Pond Infrastructure Ready: Includes a GET /health endpoint for agent health diagnostic monitoring.

Environment Variables

• Copy .env.example to .env and fill in your Slack application details:

• SLACK_BOT_TOKEN: Slack OAuth bot token starting with xoxb-

• SLACK_CHANNEL_ID: Channel or DM ID for alerts

• POLL_INTERVAL_SECONDS: Background polling frequency in seconds (default: 30)

• PORT: HTTP port for web server and health endpoint (default: 8080)

How to Run

1.Install dependencies: pip install -r requirements.txt

2.Run server: python main.py

3.Verify health: Query 
http://localhost:8080/health
