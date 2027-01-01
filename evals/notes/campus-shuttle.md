# Campus Shuttle Tracker (made-up project for testing)

## What it is
A web page that shows where the campus shuttles are. Built with React, FastAPI and Postgres. I built the backend; Priya built the map page.

## Late arrivals bug
Arrival times were wrong by up to 9 minutes every afternoon. I compared the predictions with the GPS log and found that the server stored times in UTC but the schedule table was in local time. I fixed the conversion in one place and added a check that compares predictions with real arrivals. The average error dropped from 9 minutes to under 2.

## Choosing polling over websockets
Buses report every 15 seconds, so I chose polling every 10 seconds instead of websockets. It was simpler to run on the free server and easy to cache. The tradeoff is that a position can be up to 25 seconds old.

## Ideas for later
- Text alerts when a bus is close
- Predict arrival times with a trained model
- Open it to three nearby colleges
