from common.animations.score import paint_score
from common.fonts import print_3x5, print_3x5_right, print_4x5, print_4x5_centered, print_4x5_right, print_clock, print_gfx_5x7, draw_text_right
from common.game_ids import game_id
from cfb.colors import GREY, WHITE, YELLOW, BALL_BROWN, team_color
from common.logo_store import draw_logo, get_selected_logo_variant
from common.broadcast import draw_broadcast_logo, game_logo_url

LOGO_SIZE = 30
CARD_WIDTH = 102


def is_live(game):
    return _normalized_status(game) in {
        "IN_PROGRESS",
        "HALFTIME",
        "END_PERIOD",
    }


def is_halftime(game):
    return "HALF" in _normalized_status(game)


def _normalized_status(game):
    status = str(game.status or "").strip().upper()

    if status.startswith("STATUS_"):
        status = status[len("STATUS_"):]

    return status.replace(" ", "_").replace("-", "_")

def has_down_and_distance(game):
    return (
        is_live(game)
        and 1 <= int(game.down or 0) <= 4
        and int(game.distance or 0) >= 0
    )


def has_field_position(game):
    return (
        is_live(game)
        and game.yardline_number is not None
        and 0 <= int(game.yardline_number) <= 50
    )

def _format_yardline(game):
    if not has_field_position(game):
        return ""

    if game.yardline_number == 50:
        return "50"

    if game.yardline_side:
        return (
            f"{game.yardline_side} "
            f"{game.yardline_number}"
        )

    return str(game.yardline_number)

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
    draw.point((x + 2, y + 1), fill=WHITE)  # lace
    draw.point((x + 3, y + 1), fill=BALL_BROWN)
    draw.point((x + 4, y + 1), fill=BALL_BROWN)
    
    # bottom
    draw.line([(x + 1, y + 2), (x + 3, y + 2)], fill=BALL_BROWN)

def draw_team_logo(
    image,
    team_abbreviation,
    x_start,
    y_start,
    settings,
):
    try:
        variant = get_selected_logo_variant(
            settings,
            "cfb",
            team_abbreviation,
        )

        return draw_logo(
            destination=image,
            league="cfb",
            identifier=team_abbreviation,
            x=x_start,
            y=y_start,
            variant=variant,
        )
    except (FileNotFoundError, ValueError, OSError, KeyError):
        return False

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

    # print team abbreviations
    print_gfx_5x7(draw, game.away, 15 + offset_x, 2, away_color)
    draw_text_right(draw, game.home, 86 + offset_x, 2, home_color)

    # print ranks
    if(game.away_rank != None):
        print_4x5(draw, "#" + str(game.away_rank), offset_x, 3, YELLOW)
    if(game.home_rank != None):
        print_4x5_right(draw, "#" + str(game.home_rank), 101 + offset_x, 3, YELLOW)

    if(game.status == "STATUS_SCHEDULED"):
        #start time
        print_4x5_centered(draw, game.start_time, 50 + offset_x, 2, WHITE)
        #week
        weekNumber = "Week " + str(game.week)
        print_4x5(draw, weekNumber, 19 + offset_x, 11, WHITE)
        #date
        print_4x5(draw, game.date, 54 + offset_x, 11, WHITE)
        draw_broadcast_logo(image, game.broadcast, 50 + offset_x, 24, settings, game_logo_url(game))

        # records
        print_3x5(draw, f"{game.away_wins}-{game.away_losses}", 18 + offset_x, 22, GREY)
        print_3x5_right(draw, f"{game.home_wins}-{game.home_losses}", 83 + offset_x, 22, GREY)
    else:
        if(game.status == "STATUS_FINAL" or game.status == "STATUS_FINAL_OVERTIME"):
            # print scores centered
            if game.away_score < 10:
                away_x = 21 + offset_x
            else:
                away_x = 18 + offset_x
            _led_score(
                image, draw, game, settings, game.away_score, away_x, 12,
                part="away", align="left", team=game.away,
            )

            if game.home_score < 10:
                home_x = 80 + offset_x
            else:
                home_x = 84 + offset_x
            _led_score(
                image, draw, game, settings, game.home_score, home_x, 12,
                part="home", align="right", team=game.home,
            )
            
            print_4x5_centered(draw, "FINAL", 52 + offset_x, 13, YELLOW)

            # records
            print_3x5(draw, f"{game.away_wins}-{game.away_losses}", 18 + offset_x, 22, GREY)
            print_3x5_right(draw, f"{game.home_wins}-{game.home_losses}", 83 + offset_x, 22, GREY)
        else:
            halftime = is_halftime(game)
            if halftime:
                print_4x5_centered(draw, "HT", 51 + offset_x, 8, YELLOW)
            # College overtime is untimed. Show the period and which
            # possession of that overtime is in progress.
            elif int(game.quarter or 0) > 4:
                extra = int(game.quarter) - 4
                period = "OT" if extra == 1 else f"{extra}OT"
                print_4x5_centered(draw, period, 51 + offset_x, 2, WHITE)
                drive = int(getattr(game, "ot_drive", 0) or 0)
                if drive == 1:
                    print_4x5_centered(draw, "1ST", 51 + offset_x, 8, YELLOW)
                elif drive == 2:
                    print_4x5_centered(draw, "2ND", 51 + offset_x, 8, YELLOW)
            else:
                print_4x5(draw, "Q" + str(game.quarter), 46 + offset_x, 2, WHITE)
                print_clock(draw, game.clock, 52 + offset_x, 8, YELLOW)

            if not halftime:
                if has_down_and_distance(game):
                    down_and_distance = (
                        ordinal_down(game.down)
                        + "&"
                        + str(game.distance)
                    )

                    print_4x5_centered(
                        draw,
                        down_and_distance,
                        51 + offset_x,
                        14,
                        WHITE,
                    )

                yard_text = _format_yardline(game)

                if yard_text:
                    print_4x5_centered(
                        draw,
                        yard_text,
                        51 + offset_x,
                        20,
                        WHITE,
                    )

                # print possession football
                if game.possession == game.away:
                    draw_possession_football(draw, 40 + offset_x, 3)
                elif game.possession == game.home:
                    draw_possession_football(draw, 57 + offset_x, 3)

                if (
                    game.possession in {
                        game.away,
                        game.home,
                    }
                    and has_field_position(game)
                    and game.yardline_side in {
                        game.away,
                        game.home,
                    }
                ):
                    possession_direction = (
                        "OWN"
                        if game.possession == game.yardline_side
                        else "OPP"
                    )

                    draw_field_tracker(
                        draw,
                        23 + offset_x,
                        29,
                        game.yardline_number,
                        possession_direction,
                        game.possession,
                        game.home,
                        home_color,
                    )

            # print scores centered
            if game.away_score < 10:
                away_x = 21 + offset_x
            else:
                away_x = 18 + offset_x
            _led_score(
                image, draw, game, settings, game.away_score, away_x, 14,
                part="away", align="left", team=game.away,
            )

            if game.home_score < 10:
                home_x = 80 + offset_x
            else:
                home_x = 84 + offset_x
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