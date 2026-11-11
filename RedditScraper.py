import json
import time
import os
from datetime import datetime
import praw
from prawcore.exceptions import RequestException, ResponseException
import signal
import sys

# Configuration for r/solana sorted by new
subreddit = 'solana'
limit = 100
timeframe = 'all'  # hour, day, week, month, year, all
listing = 'new'  # controversial, best, hot, new, random, rising, top

# Configuration
SUBREDDIT_NAME = 'solana'
CHECK_INTERVAL = 180  # seconds
MAX_POSTS_TO_FETCH = 99999  # Per check
MAX_STORED_POSTS = 10000000  # Maximum posts to keep in file
POSTS_FILE = 'solana_posts.json'

# Reddit API credentials are read from environment variables (or a local .env
# file, see .env.example). Never hardcode them in this file.
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass

REDDIT_CONFIG = {
    'client_id': os.environ.get('REDDIT_CLIENT_ID'),
    'client_secret': os.environ.get('REDDIT_CLIENT_SECRET'),
    'user_agent': os.environ.get('REDDIT_USER_AGENT', 'sentiment-analyzer reddit scraper'),
    'username': os.environ.get('REDDIT_USERNAME'),
    'password': os.environ.get('REDDIT_PASSWORD'),
}

_missing = [k for k, v in REDDIT_CONFIG.items() if not v]
if _missing:
    sys.exit(f"Missing Reddit credentials: {', '.join(_missing)}. "
             "Set the REDDIT_* environment variables or create a .env file (see .env.example).")


class RedditScraper:
    def __init__(self, subreddit_name, posts_file):
        self.subreddit_name = subreddit_name
        self.posts_file = posts_file
        self.reddit = None
        self.subreddit = None
        self.existing_post_ids = set()
        self.posts_data = []
        self.running = True

        # Set up signal handler for graceful shutdown
        signal.signal(signal.SIGINT, self.signal_handler)

    def signal_handler(self, sig, frame):
        print('\n\nGracefully shutting down...')
        self.running = False

    def initialize_reddit(self):
        """Initialize Reddit connection"""
        try:
            self.reddit = praw.Reddit(**REDDIT_CONFIG)
            self.subreddit = self.reddit.subreddit(self.subreddit_name)
            # Test authentication
            print(f"Authenticated as: {self.reddit.user.me()}")
            return True
        except Exception as e:
            print(f"Failed to initialize Reddit connection: {e}")
            return False

    def load_existing_posts(self):
        """Load existing posts from JSON file"""
        try:
            if os.path.exists(self.posts_file):
                with open(self.posts_file, 'r', encoding='utf-8') as f:
                    self.posts_data = json.load(f)
                    # Build set of existing IDs for O(1) lookup
                    self.existing_post_ids = {post['id'] for post in self.posts_data}
                    print(f"Loaded {len(self.posts_data)} existing posts")
                    return True
            else:
                print("No existing posts file found, starting fresh")
                self.posts_data = []
                self.existing_post_ids = set()
                return True
        except json.JSONDecodeError:
            print("Error reading posts file, starting fresh")
            self.posts_data = []
            self.existing_post_ids = set()
            return True
        except Exception as e:
            print(f"Error loading posts: {e}")
            return False

    def save_posts(self):
        """Save posts to JSON file"""
        try:
            # Sort by timestamp (newest first) and limit size
            self.posts_data.sort(key=lambda x: x['created_utc'], reverse=True)

            # Keep only the most recent posts if we exceed the limit
            if len(self.posts_data) > MAX_STORED_POSTS:
                removed_count = len(self.posts_data) - MAX_STORED_POSTS
                self.posts_data = self.posts_data[:MAX_STORED_POSTS]
                print(f"Trimmed {removed_count} old posts to maintain size limit")

            with open(self.posts_file, 'w', encoding='utf-8') as f:
                json.dump(self.posts_data, f, indent=2, ensure_ascii=False)
            return True
        except Exception as e:
            print(f"Error saving posts: {e}")
            return False

    def extract_post_data(self, post):
        """Extract relevant data from a Reddit post"""
        try:
            return {
                'id': post.id,
                'title': post.title,
                'url': post.url,
                'author': str(post.author) if post.author else '[deleted]',
                'created_utc': int(post.created_utc),
                'score': post.score,
                'upvote_ratio': post.upvote_ratio,
                'num_comments': post.num_comments,
                'selftext': post.selftext[:500] if post.selftext else '',  # Limit text length
                'link_flair_text': post.link_flair_text,
                'is_video': post.is_video,
                'scraped_at': datetime.now().strftime('%Y-%m-%d %H:%M:%S'),
                'permalink': f"https://reddit.com{post.permalink}"
            }
        except Exception as e:
            print(f"Error extracting post data: {e}")
            return None

    def scrape_new_posts(self):
        """Scrape new posts from the subreddit"""
        new_posts_count = 0

        try:
            # Fetch new posts
            posts = self.subreddit.new(limit=MAX_POSTS_TO_FETCH)

            for post in posts:
                # Check if we've already seen this post
                if post.id not in self.existing_post_ids:
                    post_data = self.extract_post_data(post)

                    if post_data:
                        self.posts_data.append(post_data)
                        self.existing_post_ids.add(post.id)
                        new_posts_count += 1

                        # Print new post info
                        print(f"New post: {post_data['title'][:80]}...")
                        print(
                            f"  Author: {post_data['author']}, Score: {post_data['score']}, Comments: {post_data['num_comments']}")

            return new_posts_count

        except RequestException as e:
            print(f"Reddit API request error: {e}")
            return 0
        except ResponseException as e:
            print(f"Reddit API response error: {e}")
            return 0
        except Exception as e:
            print(f"Error during scraping: {e}")
            return 0

    def run_monitor(self):
        """Main monitoring loop"""
        print(f"Starting Reddit monitor for r/{self.subreddit_name}")
        print(f"Checking every {CHECK_INTERVAL} seconds")
        print("Press Ctrl+C to stop\n")

        # Initialize Reddit connection
        if not self.initialize_reddit():
            print("Failed to initialize Reddit connection. Exiting.")
            return

        # Load existing posts
        if not self.load_existing_posts():
            print("Failed to load existing posts. Exiting.")
            return

        check_count = 0

        while self.running:
            try:
                check_count += 1
                print(f"\n--- Check #{check_count} at {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ---")

                # Scrape new posts
                new_count = self.scrape_new_posts()

                if new_count > 0:
                    print(f"\nFound {new_count} new posts!")
                    if self.save_posts():
                        print(f"Total posts saved: {len(self.posts_data)}")
                    else:
                        print("Failed to save posts")
                else:
                    print("No new posts found")

                # Wait for next check
                if self.running:
                    print(f"\nWaiting {CHECK_INTERVAL} seconds until next check", end='', flush=True)

                    # Sleep in 1-second intervals for responsive shutdown
                    for i in range(CHECK_INTERVAL):
                        if not self.running:
                            break
                        time.sleep(1)
                        if i % 10 == 9:  # Print dot every 10 seconds
                            print('.', end='', flush=True)

            except KeyboardInterrupt:
                print("\n\nKeyboard interrupt received")
                self.running = False
            except Exception as e:
                print(f"\nUnexpected error in monitor loop: {e}")
                if self.running:
                    print(f"Waiting {CHECK_INTERVAL} seconds before retry...")
                    time.sleep(CHECK_INTERVAL)

        print("\nMonitor stopped")
        print(f"Final post count: {len(self.posts_data)}")


def display_stats(posts_file):
    """Display statistics about collected posts"""
    try:
        with open(posts_file, 'r', encoding='utf-8') as f:
            posts = json.load(f)

        if not posts:
            print("No posts collected yet")
            return

        print("\n=== Post Collection Statistics ===")
        print(f"Total posts: {len(posts)}")

        # Get date range
        dates = [datetime.fromisoformat(p['scraped_at']) for p in posts]
        print(f"Collection period: {min(dates)} to {max(dates)}")

        # Top posts by score
        top_posts = sorted(posts, key=lambda x: x['score'], reverse=True)[:5]
        print("\nTop 5 posts by score:")
        for i, post in enumerate(top_posts, 1):
            print(f"{i}. {post['title'][:60]}... (Score: {post['score']})")

        # Most commented posts
        most_commented = sorted(posts, key=lambda x: x['num_comments'], reverse=True)[:5]
        print("\nTop 5 posts by comments:")
        for i, post in enumerate(most_commented, 1):
            print(f"{i}. {post['title'][:60]}... (Comments: {post['num_comments']})")

    except Exception as e:
        print(f"Error displaying stats: {e}")


if __name__ == "__main__":
    # Check if user wants to see stats
    if len(sys.argv) > 1 and sys.argv[1] == '--stats':
        display_stats(POSTS_FILE)
    else:
        # Run the scraper
        scraper = RedditScraper(SUBREDDIT_NAME, POSTS_FILE)
        scraper.run_monitor()