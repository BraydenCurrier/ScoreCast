from common.animations.score import paint_score
from common.fonts import print_3x5, print_3x5_right, print_4x5, print_4x5_centered, print_clock, print_gfx_5x7, draw_text_right
from common.game_ids import game_id
from nfl.colors import GREY, WHITE, YELLOW, BALL_BROWN, team_color
from common.logo_store import draw_logo, get_selected_logo_variant
from common.broadcast import draw_broadcast_logo, game_logo_url

LOGO_SIZE = 30
CARD_WIDTH = 70


def _normalized_status(game):
    status = str(getattr(game, "status", "") or "").strip().upper()
    if status.startswith("STATUS_"):
        status = status[len("STATUS_"):]
    return status.replace(" ", "_").replace("-", "_")


def is_final(game):
    return _normalized_status(game).startswith("FINAL")


def is_halftime(game):
    return "HALF" in _normalized_status(game)


def final_label(game):
    status = _normalized_status(game)
    try:
        quarter = int(game.quarter or 0)
    except (TypeError, ValueError):
        quarter = 0
    if "OVERTIME" in status or quarter > 4:
        return "F-OT"
    return "FINAL"


def ordinal_down(down):
    if down == 1:
        return "1st"
    if down == 2:
        return "2nd"
    if down == 3:
        return "3rd"
    if down == 4:
        return "4th"
    return "-"

def draw_possession_football(draw, x, y):
    # top
    draw.line([(x + 1, y), (x + 3, y)], fill=BALL_BROWN)
    
    # middle with lace
    draw.point((x, y + 1), fill=BALL_BROWN)
    draw.point((x + 1, y + 1), fill=BALL_BROWN)
    draw.point((x + 2, y + 1), fill=WHITE)  # Center lace
    draw.point((x + 3, y + 1), fill=BALL_BROWN)
    draw.point((x + 4, y + 1), fill=BALL_BROWN)
    
    # bottom
    draw.line([(x + 1, y + 2), (x + 3, y + 2)], fill=BALL_BROWN)

def draw_team_logo(
    image,
    team_abbreviation,
    x,
    y,
    settings,
):
    variant = get_selected_logo_variant(
        settings,
        "nfl",
        team_abbreviation,
    )

    return draw_logo(
        destination=image,
        league="nfl",
        identifier=team_abbreviation,
        x=x,
        y=y,
        variant=variant,
    )


def draw_field_tracker(draw, x,  y, yardline, possession_direction, possession, home_team, home_color):
    GRASS = (0, 180, 30)
    LINE_COLOR = (200, 200, 200)
    BALL_COLOR = (255, 220, 0)       
    POST_YELLOW = (255, 205, 0)
    
    # field dimensions   
    ez_width = 3
    playable_width = 50
    field_height = 6    
    
    # left endzone
    draw.rectangle([x, y, x + ez_width - 1, y + field_height - 1], fill=home_color)
    # field
    draw.rectangle([x + ez_width, y, x + ez_width + playable_width - 1, y + field_height - 1], fill=GRASS)
    # right endzone
    draw.rectangle([x + ez_width + playable_width, y, x + ez_width + playable_width + ez_width - 1, y + field_height - 1], fill=home_color)
    
    # left goal line
    left_goal_x = x + ez_width
    draw.line([left_goal_x, y, left_goal_x, y + field_height - 1], fill=LINE_COLOR)
    
    # right goal line
    right_goal_x = x + ez_width + playable_width - 1
    draw.line([right_goal_x, y, right_goal_x, y + field_height - 1], fill=LINE_COLOR)

    # yard lines
    draw.line([x + ez_width + 25, y, x + ez_width + 25, y + field_height - 1], fill=LINE_COLOR)
    draw.point((x + ez_width + 10, y), fill=LINE_COLOR)
    draw.point((x + ez_width + playable_width - 10, y), fill=LINE_COLOR)

    is_home_attacking = (possession == home_team)
    
    if is_home_attacking:
        if possession_direction == "OWN":
            absolute_yards = 100 - yardline
        else:
            absolute_yards = yardline
            
        pixel_offset = int(absolute_yards / 2)
        scrimmage_x = x + ez_width + pixel_offset
        
        # line of scrimmage
        draw.line([scrimmage_x, y, scrimmage_x, y + field_height - 1], fill=BALL_COLOR)
        
        # draw football
        fx = scrimmage_x + 4
        fy = y - 3
        
        draw_possession_football(draw, fx - 4, fy)

    else:
        if possession_direction == "OWN":
            absolute_yards = yardline
        else:
            absolute_yards = 100 - yardline
            
        pixel_offset = int(absolute_yards / 2)
        scrimmage_x = x + ez_width + pixel_offset
        
        # line of scrimmage
        draw.line([scrimmage_x, y, scrimmage_x, y + field_height - 1], fill=BALL_COLOR)
        
        # draw football
        fx = scrimmage_x
        fy = y - 3
        
        draw_possession_football(draw, fx - 4, fy)

    # draw left field goal
    lx = x - 1
    y = y - 4  
    draw.line([(lx, y), (lx, y + 2)], fill=POST_YELLOW)          
    draw.line([(lx + 2, y), (lx + 2, y + 2)], fill=POST_YELLOW)  
    draw.line([(lx, y + 2), (lx + 2, y + 2)], fill=POST_YELLOW)  
    draw.line([(lx + 1, y + 3), (lx + 1, y + 5)], fill=POST_YELLOW) 

    # draw right field goal
    rx = x + ez_width + playable_width + ez_width - 2
    draw.line([(rx, y), (rx, y + 2)], fill=POST_YELLOW)          
    draw.line([(rx + 2, y), (rx + 2, y + 2)], fill=POST_YELLOW)  
    draw.line([(rx, y + 2), (rx + 2, y + 2)], fill=POST_YELLOW)  
    draw.line([(rx + 1, y + 3), (rx + 1, y + 5)], fill=POST_YELLOW) 


def _led_score(image, draw, game, settings, score, x, y, *, part, align, team):
    paint_score(
        image,
        draw,
        game_id=game_id(game),
        part=part,
        score=score,
        x=x,
        y=y,
        color=YELLOW,
        align=align,
        font="5x7",
        team_color=team_color(team),
        settings=settings,
    )


def render_football_game_onto(image, draw, game, offset_x, settings):

    away_color = team_color(game.away)
    home_color = team_color(game.home)

    #teams
    print_gfx_5x7(draw, game.away, 2 + offset_x, 2, away_color)
    draw_text_right(draw, game.home, CARD_WIDTH - 2 + offset_x, 2, home_color)

    if(game.status == "STATUS_SCHEDULED"):
        #start time
        print_4x5_centered(draw, game.start_time, 34 + offset_x, 2, WHITE)
        #week
        weekNumber = "Week " + str(game.week)
        print_4x5(draw, weekNumber, 2 + offset_x, 11, WHITE)
        #date
        print_4x5(draw, game.date, 41 + offset_x, 11, WHITE)
        if game.broadcast:
                    draw_broadcast_logo(image, game.broadcast, 34 + offset_x, 24, settings, game_logo_url(game))
        # records
        print_3x5(draw, f"{game.away_wins}-{game.away_losses}", 2 + offset_x, 22, GREY)
        print_3x5_right(draw, f"{game.home_wins}-{game.home_losses}", 66 + offset_x, 22, GREY)

    elif is_final(game):
        if game.away_score < 10:
            away_x = 8 + offset_x
        else:
            away_x = 5 + offset_x
        _led_score(
            image, draw, game, settings, game.away_score, away_x, 12,
            part="away", align="left", team=game.away,
        )

        if game.home_score < 10:
            home_x = 61 + offset_x
        else:
            home_x = 64 + offset_x
        _led_score(
            image, draw, game, settings, game.home_score, home_x, 12,
            part="home", align="right", team=game.home,
        )

        print_4x5_centered(draw, final_label(game), 35 + offset_x, 13, YELLOW)
        print_3x5(draw, f"{game.away_wins}-{game.away_losses}", 2 + offset_x, 22, GREY)
        print_3x5_right(draw, f"{game.home_wins}-{game.home_losses}", 66 + offset_x, 22, GREY)

    else:
        if is_halftime(game):
            print_4x5_centered(draw, "HT", 35 + offset_x, 8, YELLOW)
        else:
            # quarter
            print_4x5(draw, "Q" + str(game.quarter), 30 + offset_x, 2, WHITE)

            # time
            print_clock(draw, game.clock, 36 + offset_x, 8, YELLOW)
            if game.yardline_number != 0:
                # down and distance
                downAndDistance = ordinal_down(game.down) + "&" + str(game.distance)
                print_4x5_centered(draw, downAndDistance, 35 + offset_x, 14, WHITE)

                # yardline
                yard = game.yardline_side + " " + str(game.yardline_number)
                print_4x5_centered(draw, yard, 35 + offset_x, 20, WHITE)

            # possession
            if game.possession == game.away:
                draw_possession_football(draw, 8 + offset_x, 10)
            else:
                draw_possession_football(draw, 56 + offset_x, 10)

            # football field
            if game.possession == game.yardline_side:
                draw_field_tracker(draw, 7 + offset_x, 29, game.yardline_number, "OWN", game.possession, game.home, home_color)
            else:
                draw_field_tracker(draw, 7 + offset_x, 29, game.yardline_number, "OPP", game.possession, game.home, home_color)

        # print scores centered
        if game.away_score < 10:
            away_x = 8 + offset_x
        else:
            away_x = 5 + offset_x
        _led_score(
            image, draw, game, settings, game.away_score, away_x, 14,
            part="away", align="left", team=game.away,
        )

        if game.home_score < 10:
            home_x = 61 + offset_x
        else:
            home_x = 64 + offset_x
        _led_score(
            image, draw, game, settings, game.home_score, home_x, 14,
            part="home", align="right", team=game.home,
        )

def render_game_strip_onto(image, draw, game, offset_x, settings):
    # away logo
    draw_team_logo(image, game.away, offset_x, 1, settings)

    # score card
    render_football_game_onto(image, draw, game, offset_x + LOGO_SIZE, settings)

    # home logo
    draw_team_logo(image, game.home, offset_x + LOGO_SIZE + CARD_WIDTH, 1, settings)    